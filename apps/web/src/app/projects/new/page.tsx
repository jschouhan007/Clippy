"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  UploadCloud,
  ArrowLeft,
  Loader2,
  Sparkles,
  Scissors,
  Link2,
  Search,
  Zap,
} from "lucide-react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useProgressEta } from "@/lib/eta";
import { ProbedUrlInfo } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";
import {
  PreProcessTrimmer,
  TrimRange,
  formatTimecode,
} from "@/components/import/PreProcessTrimmer";

export default function NewProjectPage() {
  const router = useRouter();
  const { toast } = useStudio();

  const [sourceMode, setSourceMode] = useState<"file" | "url">("file");
  const [projectName, setProjectName] = useState("");

  // Local file state
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [trimRange, setTrimRange] = useState<TrimRange | null>(null);

  // YouTube / URL state
  const [videoUrl, setVideoUrl] = useState("");
  const [probingUrl, setProbingUrl] = useState(false);
  const [probedInfo, setProbedInfo] = useState<ProbedUrlInfo | null>(null);
  const [maxHeightCap, setMaxHeightCap] = useState<number | null>(null); // null = highest available

  // Progress / submit state
  const [submitting, setSubmitting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadStage, setUploadStage] = useState("");
  const [activeCreatedAt, setActiveCreatedAt] = useState<string | null>(null);

  const importEta = useProgressEta(
    submitting ? `import:${sourceMode}:${file?.name || videoUrl || "media"}` : null,
    submitting,
    uploadProgress !== null ? uploadProgress / 100 : null,
    activeCreatedAt
  );

  useEffect(() => {
    if (!file) {
      setPreviewUrl(null);
      if (sourceMode === "file") setTrimRange(null);
      return;
    }
    const objUrl = URL.createObjectURL(file);
    setPreviewUrl(objUrl);
    return () => {
      URL.revokeObjectURL(objUrl);
    };
  }, [file, sourceMode]);

  const handleModeSwitch = (mode: "file" | "url") => {
    if (submitting) return;
    setSourceMode(mode);
    setTrimRange(null);
    setUploadProgress(null);
    setUploadStage("");
  };

  const handleProbeUrl = async () => {
    const clean = videoUrl.trim();
    if (!clean) {
      toast.error("Paste a YouTube or video URL first");
      return;
    }
    setProbingUrl(true);
    setProbedInfo(null);
    setTrimRange(null);
    try {
      const info = await api.probeVideoUrl(clean);
      setProbedInfo(info);
      setMaxHeightCap(null); // always default to highest quality available
      if (!projectName.trim() && info.title) {
        setProjectName(info.title);
      }
      toast.success(
        `Ready to trim & download (${info.best_quality_label})`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not inspect video URL");
    } finally {
      setProbingUrl(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    if (sourceMode === "url") {
      const cleanUrl = videoUrl.trim();
      if (!cleanUrl) {
        toast.error("Paste a YouTube or video URL first");
        return;
      }
      if (!probedInfo) {
        await handleProbeUrl();
        return;
      }

      setSubmitting(true);
      setUploadProgress(2);
      setUploadStage("Starting highest-quality download...");
      setActiveCreatedAt(null);

      const effectiveName =
        projectName.trim() || probedInfo.title || "YouTube Video";
      const trimArgs = trimRange?.isTrimmed
        ? { start: trimRange.start, end: trimRange.end }
        : undefined;

      try {
        const proj = await api.createProjectFromUrl({
          url: cleanUrl,
          name: effectiveName,
          max_height: maxHeightCap,
          trim_start: trimArgs?.start ?? null,
          trim_end: trimArgs?.end ?? null,
        });
        setActiveCreatedAt(proj.created_at || null);

        // Poll download + optional trim right here until ready before opening Studio
        while (true) {
          await new Promise((r) => setTimeout(r, 1200));
          const latest = await api.getProject(proj.id);
          setUploadProgress(Math.round((latest.progress ?? 0.05) * 100));
          setUploadStage(latest.stage_message || `Status: ${latest.status}`);

          if (latest.status === "ready" || latest.status === "completed") {
            setUploadProgress(100);
            setUploadStage("Ready! Opening Creator Studio...");
            toast.success(
              trimArgs
                ? `Downloaded (${maxHeightCap ? `${maxHeightCap}p` : "highest quality"}) & trimmed (${formatTimecode(trimArgs.start)} → ${formatTimecode(trimArgs.end)})!`
                : "Downloaded highest-quality video! Opening Studio..."
            );
            router.push(`/projects/${proj.id}`);
            return;
          }
          if (latest.status === "error" || latest.status === "failed") {
            throw new Error(latest.error || "YouTube / URL download failed");
          }
        }
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to ingest video URL");
        setSubmitting(false);
        setUploadProgress(null);
        setUploadStage("");
        setActiveCreatedAt(null);
      }
      return;
    }

    if (!file) {
      toast.error("Choose a local video file first");
      return;
    }

    setSubmitting(true);
    setUploadProgress(2);
    setUploadStage("Creating local project...");
    setActiveCreatedAt(null);

    const effectiveName = projectName.trim() || file.name.replace(/\.[^/.]+$/, "");
    const trimArgs = trimRange?.isTrimmed
      ? { start: trimRange.start, end: trimRange.end }
      : undefined;

    try {
      const proj = await api.createProject(effectiveName);
      setActiveCreatedAt(proj.created_at || null);
      const localPath = (file as File & { path?: string }).path;

      try {
        if (localPath) {
          setUploadProgress(45);
          setUploadStage(
            trimArgs
              ? `Trimming ${formatTimecode(trimArgs.start)} → ${formatTimecode(trimArgs.end)} directly from disk...`
              : "Linking local video file (zero copy)..."
          );
          await api.importLocalAsset(proj.id, {
            local_path: localPath,
            trim_start: trimArgs?.start ?? null,
            trim_end: trimArgs?.end ?? null,
          });
          setUploadProgress(100);
        } else {
          await api.uploadAsset(
            proj.id,
            file,
            (pct, loaded, total) => {
              setUploadProgress(pct);
              if (pct >= 99) {
                setUploadStage(
                  trimArgs
                    ? `Trimming selected range (${formatTimecode(trimArgs.start)} → ${formatTimecode(trimArgs.end)})...`
                    : "Probing media metadata..."
                );
              } else {
                const loadedMb = (loaded / (1024 * 1024)).toFixed(1);
                const totalMb = (total / (1024 * 1024)).toFixed(1);
                setUploadStage(`Importing ${loadedMb} / ${totalMb} MB...`);
              }
            },
            trimArgs
          );
        }
      } catch (upErr) {
        await api.deleteProject(proj.id).catch(() => {});
        throw upErr;
      }

      setUploadProgress(100);
      setUploadStage("Ready! Opening Creator Studio...");
      toast.success(
        trimArgs
          ? `Trimmed (${formatTimecode(trimArgs.start)} → ${formatTimecode(trimArgs.end)}) & ready!`
          : "Video imported! Opening Creator Studio..."
      );
      router.push(`/projects/${proj.id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to import video");
      setSubmitting(false);
      setUploadProgress(null);
      setUploadStage("");
      setActiveCreatedAt(null);
    }
  };

  const hasReadySource =
    sourceMode === "file" ? Boolean(file) : Boolean(probedInfo);

  return (
    <div className="max-w-3xl mx-auto py-3 space-y-6">
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-cf-muted hover:text-cf-text transition-colors"
      >
        <ArrowLeft className="w-3.5 h-3.5" /> Back to Studio
      </Link>

      <div className="space-y-1.5">
        <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text">
          Import &amp; Trim Video
        </h1>
        <p className="text-sm text-cf-muted">
          Load a local file or paste a YouTube link at highest quality — pre-trim to the exact range you want before entering Creator Studio.
        </p>
      </div>

      {/* Workflow Strip */}
      <div className="grid grid-cols-3 gap-2 text-[11px] font-mono">
        {[
          { step: "01", text: sourceMode === "url" ? "Fetch YouTube link" : "Choose local video", active: true },
          { step: "02", text: "Trim range (optional)", active: hasReadySource },
          { step: "03", text: "GPU Clip Studio", active: false },
        ].map((item) => (
          <div
            key={item.step}
            className={`px-3 py-2 rounded-lg border flex items-center gap-2 ${
              item.active
                ? "bg-cf-moss/60 border-cf-accent/25 text-cf-text"
                : "bg-cf-panel border-cf-border text-cf-dim"
            }`}
          >
            <span className="font-bold text-cf-accent">{item.step}</span>
            <span className="truncate">{item.text}</span>
          </div>
        ))}
      </div>

      <Card className="p-5 sm:p-6 space-y-5">
        {/* Source Type Switcher */}
        <div className="grid grid-cols-2 gap-2 p-1 rounded-xl bg-cf-deep border border-cf-border">
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleModeSwitch("file")}
            className={`flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs sm:text-sm font-medium border transition-colors ${
              sourceMode === "file"
                ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                : "border-transparent text-cf-muted hover:text-cf-text"
            }`}
          >
            <UploadCloud className="w-4 h-4" />
            Local Video File
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleModeSwitch("url")}
            className={`flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs sm:text-sm font-medium border transition-colors ${
              sourceMode === "url"
                ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                : "border-transparent text-cf-muted hover:text-cf-text"
            }`}
          >
            <Link2 className="w-4 h-4" />
            YouTube / Video Link
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-5">
          <div>
            <label className="cf-label">Project Title (Optional)</label>
            <input
              type="text"
              placeholder="e.g. Founders Podcast Ep. 42"
              value={projectName}
              onChange={(e) => setProjectName(e.target.value)}
              disabled={submitting}
              className="cf-input py-2.5"
            />
          </div>

          {sourceMode === "file" ? (
            <>
              <div>
                <label className="cf-label">Local Video File</label>
                <label
                  className={`flex flex-col items-center justify-center w-full border-2 border-dashed rounded-xl cursor-pointer transition-colors p-5 text-center ${
                    file
                      ? "border-cf-accent/60 bg-cf-moss/40 py-3.5"
                      : "h-40 border-cf-border hover:border-cf-accent/60 bg-cf-deep"
                  }`}
                >
                  {file ? (
                    <div className="flex items-center gap-3 text-xs">
                      <UploadCloud className="w-5 h-5 text-cf-accent shrink-0" />
                      <span className="font-semibold text-cf-text">{file.name}</span>
                      <span className="text-cf-accent underline">Choose a different file</span>
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <UploadCloud className="w-9 h-9 text-cf-dim mx-auto" />
                      <div className="text-sm font-medium text-cf-text">
                        Click or drop a local MP4, MOV, MKV, WebM, or AVI file
                      </div>
                      <div className="text-xs font-mono text-cf-dim">
                        Preview &amp; trim before processing · Original file untouched
                      </div>
                    </div>
                  )}
                  <input
                    type="file"
                    accept="video/*"
                    disabled={submitting}
                    onChange={(e) => setFile(e.target.files?.[0] || null)}
                    className="hidden"
                  />
                </label>
              </div>

              {file && previewUrl && (
                <PreProcessTrimmer
                  videoSrc={previewUrl}
                  fileName={file.name}
                  fileSizeBytes={file.size}
                  onRangeChange={setTrimRange}
                />
              )}
            </>
          ) : (
            <div className="space-y-4">
              <div>
                <label className="cf-label">YouTube or Video URL</label>
                <div className="flex flex-col sm:flex-row gap-2">
                  <input
                    type="url"
                    placeholder="https://www.youtube.com/watch?v=... or youtu.be/..."
                    value={videoUrl}
                    onChange={(e) => {
                      setVideoUrl(e.target.value);
                      if (probedInfo) {
                        setProbedInfo(null);
                        setTrimRange(null);
                      }
                    }}
                    disabled={submitting || probingUrl}
                    className="cf-input py-2.5 flex-1"
                  />
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={handleProbeUrl}
                    disabled={submitting || probingUrl || !videoUrl.trim()}
                    className="shrink-0"
                  >
                    {probingUrl ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <Search className="w-4 h-4" />
                    )}
                    {probingUrl ? "Checking Video..." : "Load Video & Trim Range"}
                  </Button>
                </div>
                <p className="text-[11px] text-cf-dim mt-1.5 font-mono">
                  Downloads via local yt-dlp + FFmpeg in the highest resolution available (up to 4K/2160p).
                </p>
              </div>

              {probedInfo && (
                <div className="space-y-4">
                  {/* Highest Quality Selector Bar */}
                  <div className="p-3.5 rounded-xl bg-cf-panel border border-cf-border flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-xs">
                      <Zap className="w-4 h-4 text-cf-accent shrink-0" />
                      <div>
                        <div className="font-semibold text-cf-text">
                          Highest Detected: <span className="font-mono text-cf-accent">{probedInfo.best_quality_label}</span>
                        </div>
                        {probedInfo.uploader && (
                          <div className="text-[11px] text-cf-muted">
                            Channel: {probedInfo.uploader}
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-2 text-xs">
                      <label htmlFor="yt-quality-cap" className="text-cf-muted font-mono">
                        Quality:
                      </label>
                      <select
                        id="yt-quality-cap"
                        value={maxHeightCap === null ? "highest" : String(maxHeightCap)}
                        onChange={(e) =>
                          setMaxHeightCap(
                            e.target.value === "highest" ? null : Number(e.target.value)
                          )
                        }
                        disabled={submitting}
                        className="cf-select py-1 px-2.5 text-xs font-mono"
                      >
                        <option value="highest">
                          Highest Available ({probedInfo.best_quality_label})
                        </option>
                        {probedInfo.available_heights
                          .filter((h) => h <= 2160 && h >= 480)
                          .map((h) => (
                            <option key={h} value={String(h)}>
                              Up to {h}p{h >= 2160 ? " (4K)" : h >= 1440 ? " (2K)" : ""}
                            </option>
                          ))}
                      </select>
                    </div>
                  </div>

                  {/* Interactive Pre-Download Trimmer */}
                  <PreProcessTrimmer
                    videoSrc={probedInfo.preview_url || null}
                    fileName={probedInfo.title}
                    knownDuration={probedInfo.duration}
                    thumbnailUrl={probedInfo.thumbnail}
                    subtitle={maxHeightCap ? `${maxHeightCap}p Max` : probedInfo.best_quality_label}
                    onRangeChange={setTrimRange}
                  />
                </div>
              )}
            </div>
          )}

          {submitting && uploadProgress !== null && (
            <div className="p-3.5 rounded-xl bg-cf-moss/65 border border-cf-accent/30 space-y-2">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-cf-text truncate">
                  {uploadStage || "Importing source video..."}
                </span>
                <span className="font-mono tabular-nums font-semibold text-cf-accent shrink-0">
                  {Math.round(uploadProgress)}%
                </span>
              </div>
              <Progress value={uploadProgress} max={100} />
              {(importEta.elapsedText || importEta.etaText) && (
                <div className="flex items-center justify-between text-[11px] font-mono text-cf-muted">
                  <span>{importEta.elapsedText}</span>
                  <span className="text-cf-accent">{importEta.etaText}</span>
                </div>
              )}
            </div>
          )}

          <div className="flex justify-end pt-2 border-t border-cf-border">
            {sourceMode === "url" ? (
              <Button
                type="submit"
                disabled={submitting || probingUrl || !videoUrl.trim()}
                size="lg"
              >
                {submitting || probingUrl ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : trimRange?.isTrimmed ? (
                  <Scissors className="w-4 h-4" />
                ) : (
                  <Zap className="w-4 h-4" />
                )}
                {!probedInfo
                  ? "Load YouTube Info & Trim Range"
                  : trimRange?.isTrimmed
                  ? `Download Trimmed (${formatTimecode(trimRange.start)} → ${formatTimecode(trimRange.end)}) & Open Studio`
                  : `Download Highest Quality & Open Studio`}
              </Button>
            ) : (
              <Button type="submit" disabled={submitting || !file} size="lg">
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : trimRange?.isTrimmed ? (
                  <Scissors className="w-4 h-4" />
                ) : (
                  <Sparkles className="w-4 h-4" />
                )}
                {trimRange?.isTrimmed
                  ? "Trim Selected Range & Open Studio"
                  : "Import & Open Studio"}
              </Button>
            )}
          </div>
        </form>
      </Card>
    </div>
  );
}
