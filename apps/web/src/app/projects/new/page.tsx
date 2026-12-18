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
  CheckCircle2,
} from "lucide-react";
import Link from "next/link";
import { api, getRemoteBackendConfig } from "@/lib/api";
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
  const [usedLocalRelay, setUsedLocalRelay] = useState(false);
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

  const isYoutubeBotError = (msg: string) =>
    /sign in to confirm|not a bot|--cookies|failed to probe video url|http error 403/i.test(msg);

  const handleProbeUrl = async () => {
    const clean = videoUrl.trim();
    if (!clean) {
      toast.error("Paste a YouTube or video URL first");
      return;
    }
    setProbingUrl(true);
    setProbedInfo(null);
    setUsedLocalRelay(false);
    setTrimRange(null);
    try {
      let info: ProbedUrlInfo;
      let viaRelay = false;
      try {
        info = await api.probeVideoUrl(clean);
      } catch (probeErr) {
        const msg = probeErr instanceof Error ? probeErr.message : String(probeErr);
        const remote = getRemoteBackendConfig();
        if (remote && isYoutubeBotError(msg) && (await api.isLocalBackendReachable())) {
          info = await api.probeVideoUrlLocal(clean);
          viaRelay = true;
        } else if (remote && isYoutubeBotError(msg)) {
          throw new Error(
            "YouTube blocked Colab's IP. Keep your local backend running (start_clipcat.bat) so ClipCat can auto-download via your PC home IP, or upload the MP4 file directly."
          );
        } else {
          throw probeErr;
        }
      }
      setProbedInfo(info);
      setUsedLocalRelay(viaRelay);
      setMaxHeightCap(null);
      if (!projectName.trim() && info.title) {
        setProjectName(info.title);
      }
      toast.success(
        viaRelay
          ? `Colab IP was bot-blocked by YouTube — loaded via your PC home IP (${info.best_quality_label})!`
          : `Ready to trim & download (${info.best_quality_label})`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not inspect video URL");
    } finally {
      setProbingUrl(false);
    }
  };

  const ingestUrlViaLocalRelayToColab = async (
    cleanUrl: string,
    effectiveName: string,
    trimArgs?: { start: number; end: number }
  ) => {
    setUploadStage("Downloading & trimming via your PC home IP...");
    const localProj = await api.createProjectFromUrlLocal({
      url: cleanUrl,
      name: effectiveName,
      max_height: maxHeightCap,
      trim_start: trimArgs?.start ?? null,
      trim_end: trimArgs?.end ?? null,
    });
    setActiveCreatedAt(localProj.created_at || null);

    try {
      while (true) {
        await new Promise((r) => setTimeout(r, 1200));
        const latest = await api.getProjectLocal(localProj.id);
        setUploadProgress(Math.max(5, Math.min(50, Math.round((latest.progress ?? 0.05) * 50))));
        setUploadStage(`PC Home IP: ${latest.stage_message || latest.status}`);

        if (latest.status === "ready" || latest.status === "completed") {
          break;
        }
        if (latest.status === "error" || latest.status === "failed") {
          throw new Error(latest.error || "Local YouTube download failed");
        }
      }

      setUploadProgress(52);
      setUploadStage("Preparing trimmed MP4 for Colab T4 upload...");
      const localFile = await api.fetchLocalSourceFile(localProj.id, effectiveName);

      const colabProj = await api.createProject(effectiveName);
      try {
        await api.uploadAsset(
          colabProj.id,
          localFile,
          (pct, loaded, total) => {
            setUploadProgress(52 + Math.round(pct * 0.48));
            const loadedMb = (loaded / (1024 * 1024)).toFixed(1);
            const totalMb = (total / (1024 * 1024)).toFixed(1);
            setUploadStage(`Uploading to Colab T4 (${loadedMb} / ${totalMb} MB)...`);
          }
        );
      } catch (upErr) {
        await api.deleteProject(colabProj.id).catch(() => {});
        throw upErr;
      }

      setUploadProgress(100);
      setUploadStage("Ready on Colab T4! Opening Creator Studio...");
      toast.success(
        trimArgs
          ? `Downloaded via PC & sent (${formatTimecode(trimArgs.start)} → ${formatTimecode(trimArgs.end)}) to Colab T4!`
          : "Downloaded via PC & sent to Colab T4!"
      );
      router.push(`/projects/${colabProj.id}`);
    } finally {
      await api.deleteProjectLocal(localProj.id).catch(() => {});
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
        if (usedLocalRelay && getRemoteBackendConfig()) {
          await ingestUrlViaLocalRelayToColab(cleanUrl, effectiveName, trimArgs);
          return;
        }

        const proj = await api.createProjectFromUrl({
          url: cleanUrl,
          name: effectiveName,
          max_height: maxHeightCap,
          trim_start: trimArgs?.start ?? null,
          trim_end: trimArgs?.end ?? null,
        });
        setActiveCreatedAt(proj.created_at || null);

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
            const errMsg = latest.error || "YouTube / URL download failed";
            if (
              getRemoteBackendConfig() &&
              isYoutubeBotError(errMsg) &&
              (await api.isLocalBackendReachable())
            ) {
              await api.deleteProject(proj.id).catch(() => {});
              await ingestUrlViaLocalRelayToColab(cleanUrl, effectiveName, trimArgs);
              return;
            }
            throw new Error(errMsg);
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
    <div className="max-w-4xl mx-auto py-2 space-y-6 cf-animate-enter">
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-cf-panel border border-cf-border text-xs font-medium text-cf-muted hover:text-cf-text hover:border-cf-accent/40 transition-all"
      >
        <ArrowLeft className="w-3.5 h-3.5" /> Back to Studio
      </Link>

      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div className="space-y-1.5">
          <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-cf-moss border border-cf-accent/35 text-[10px] font-mono font-semibold text-cf-accent uppercase tracking-wider">
            <Scissors className="w-3 h-3" />
            Zero-Loss Ingest Pipeline
          </div>
          <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.03em] text-cf-text">
            Import &amp; Pre-Trim Video
          </h1>
          <p className="text-sm text-cf-muted max-w-2xl">
            Load a local file or paste a YouTube link at highest quality — optionally select a narrower time window before transcription and clipping run.
          </p>
        </div>
      </div>

      {/* Interactive Stepper */}
      <div className="grid grid-cols-3 gap-2.5 text-xs font-mono">
        {[
          { step: "01", text: sourceMode === "url" ? "Fetch YouTube Link" : "Choose Local File", active: true, done: hasReadySource },
          { step: "02", text: "Pre-Trim Range", active: hasReadySource, done: Boolean(trimRange?.isTrimmed) },
          { step: "03", text: "Open Creator Studio", active: submitting, done: false },
        ].map((item) => (
          <div
            key={item.step}
            className={`px-3.5 py-2.5 rounded-2xl border flex items-center gap-2 transition-all ${
              item.done
                ? "bg-cf-moss/75 border-cf-accent/45 text-cf-text"
                : item.active
                ? "bg-cf-panel border-cf-accent/30 text-cf-text shadow-sm"
                : "bg-cf-panel/60 border-cf-border text-cf-dim"
            }`}
          >
            {item.done ? (
              <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0" />
            ) : (
              <span className="font-bold text-cf-accent">{item.step}</span>
            )}
            <span className="truncate">{item.text}</span>
          </div>
        ))}
      </div>

      <Card className="p-5 sm:p-7 space-y-6">
        {/* Source Type Segmented Switcher */}
        <div className="grid grid-cols-2 gap-1.5 p-1.5 rounded-2xl bg-cf-deep border border-cf-border">
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleModeSwitch("file")}
            className={`flex items-center justify-center gap-2 py-2.5 px-3 rounded-xl text-xs sm:text-sm font-medium transition-all ${
              sourceMode === "file"
                ? "bg-cf-raised text-cf-accent border border-cf-accent/40 font-semibold shadow-sm"
                : "border border-transparent text-cf-muted hover:text-cf-text"
            }`}
          >
            <UploadCloud className="w-4 h-4" />
            Local Video File
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleModeSwitch("url")}
            className={`flex items-center justify-center gap-2 py-2.5 px-3 rounded-xl text-xs sm:text-sm font-medium transition-all ${
              sourceMode === "url"
                ? "bg-cf-raised text-cf-accent border border-cf-accent/40 font-semibold shadow-sm"
                : "border border-transparent text-cf-muted hover:text-cf-text"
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
              className="cf-input"
            />
          </div>

          {sourceMode === "file" ? (
            <>
              <div>
                <label className="cf-label">Local Video File</label>
                <label
                  className={`flex flex-col items-center justify-center w-full border-2 border-dashed rounded-2xl cursor-pointer transition-all p-6 text-center ${
                    file
                      ? "border-cf-accent/60 bg-cf-moss/40 py-4"
                      : "h-44 border-cf-border hover:border-cf-accent/60 hover:bg-cf-moss/20 bg-cf-deep/80"
                  }`}
                >
                  {file ? (
                    <div className="flex flex-wrap items-center justify-center gap-3 text-xs">
                      <div className="p-2 rounded-xl bg-cf-moss text-cf-accent border border-cf-accent/35">
                        <UploadCloud className="w-5 h-5" />
                      </div>
                      <span className="font-semibold text-cf-text">{file.name}</span>
                      <span className="px-2.5 py-1 rounded-full bg-cf-raised border border-cf-border text-cf-accent text-[11px] font-medium">
                        Change file
                      </span>
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      <div className="w-12 h-12 rounded-2xl bg-cf-raised border border-cf-border flex items-center justify-center mx-auto text-cf-accent">
                        <UploadCloud className="w-6 h-6" />
                      </div>
                      <div className="text-sm font-semibold text-cf-text">
                        Click or drop an MP4, MOV, MKV, WebM, or AVI file
                      </div>
                      <div className="text-xs font-mono text-cf-dim">
                        Instant preview &amp; non-destructive range trim · Original untouched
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
                <div className="flex flex-col sm:flex-row gap-2.5">
                  <input
                    type="url"
                    placeholder="https://www.youtube.com/watch?v=... or youtu.be/..."
                    value={videoUrl}
                    onChange={(e) => {
                      setVideoUrl(e.target.value);
                      if (probedInfo) {
                        setProbedInfo(null);
                        setUsedLocalRelay(false);
                        setTrimRange(null);
                      }
                    }}
                    disabled={submitting || probingUrl}
                    className="cf-input flex-1"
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
                      <Search className="w-4 h-4 text-cf-accent" />
                    )}
                    {probingUrl ? "Checking Video..." : "Load Video & Trim Range"}
                  </Button>
                </div>
                <p className="text-[11px] text-cf-dim mt-1.5 font-mono">
                  Section-only download via local yt-dlp + FFmpeg in highest resolution (up to 4K/2160p).
                </p>
              </div>

              {probedInfo && (
                <div className="space-y-4">
                  <div className="p-4 rounded-2xl bg-cf-deep/90 border border-cf-border flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-2.5 text-xs">
                      <span className="p-2 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent shrink-0">
                        <Zap className="w-4 h-4" />
                      </span>
                      <div>
                        <div className="font-semibold text-cf-text">
                          Highest Detected: <span className="font-mono text-cf-accent">{probedInfo.best_quality_label}</span>
                        </div>
                        {probedInfo.uploader && (
                          <div className="text-[11px] text-cf-muted">
                            Channel: {probedInfo.uploader}
                          </div>
                        )}
                        {usedLocalRelay && (
                          <div className="text-[11px] font-mono text-cf-accent mt-0.5">
                            Home-IP Relay active: downloads trimmed MP4 on PC, then auto-uploads to Colab T4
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
                        className="cf-select py-1.5 px-3 text-xs font-mono"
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
            <div className="p-4 rounded-2xl bg-cf-moss/65 border border-cf-accent/35 space-y-2.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-medium text-cf-text truncate">
                  {uploadStage || "Importing source video..."}
                </span>
                <span className="font-mono tabular-nums font-bold text-cf-accent shrink-0">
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

          <div className="flex justify-end pt-3 border-t border-cf-border">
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
