"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import {
  UploadCloud,
  Link2,
  ListPlus,
  ArrowLeft,
  Loader2,
  Film,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { api, ApiError } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";
import { AuthGuard } from "@/components/auth/AuthGuard";

function NewProjectContent() {
  const router = useRouter();
  const { toast } = useStudio();
  const [mode, setMode] = useState<"url" | "batch" | "upload">("url");

  const [url, setUrl] = useState("");
  const [projectName, setProjectName] = useState("");
  const [batchUrls, setBatchUrls] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadStage, setUploadStage] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setUploadProgress(null);
    setUploadStage("");
    try {
      if (mode === "url") {
        if (!url.trim()) return;
        setUploadProgress(15);
        setUploadStage("Queuing YouTube / video URL download...");
        const proj = await api.createProjectFromUrl(
          url.trim(),
          projectName.trim() || undefined
        );
        setUploadProgress(100);
        toast.success("Video download started! Opening workspace...");
        router.push(`/projects/${proj.id}`);
      } else if (mode === "batch") {
        const urls = batchUrls
          .split(/\r?\n/)
          .map((u) => u.trim())
          .filter((u) => u.startsWith("http"));
        if (urls.length === 0) {
          toast.error("Provide at least one valid URL");
          setSubmitting(false);
          return;
        }
        setUploadProgress(25);
        setUploadStage(`Queuing ${urls.length} URL download(s)...`);
        const created = await api.batchCreateProjectsFromUrls(urls);
        setUploadProgress(100);
        toast.success(`Queued ${created.length} video downloads!`);
        router.push("/studio");
      } else {
        if (!file) {
          toast.error("Choose a video file first");
          setSubmitting(false);
          return;
        }
        setUploadProgress(2);
        setUploadStage("Creating project record...");
        const proj = await api.createProject(
          projectName.trim() || file.name.replace(/\.[^/.]+$/, "")
        );
        try {
          await api.uploadAsset(proj.id, file, (pct, loaded, total) => {
            setUploadProgress(pct);
            if (pct >= 99) {
              setUploadStage("Fingerprinting & probing media metadata...");
            } else {
              const loadedMb = (loaded / (1024 * 1024)).toFixed(1);
              const totalMb = (total / (1024 * 1024)).toFixed(1);
              setUploadStage(`Uploading ${loadedMb} / ${totalMb} MB...`);
            }
          });
        } catch (upErr) {
          await api.deleteProject(proj.id).catch(() => {});
          throw upErr;
        }
        setUploadProgress(100);
        setUploadStage("Ready! Opening Creator Studio...");
        toast.success("Video uploaded! Opening Creator Studio...");
        router.push(`/projects/${proj.id}`);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 402) {
        toast.info(err.message);
        router.push("/plans");
        return;
      }
      toast.error(err instanceof Error ? err.message : "Failed to create project");
      setSubmitting(false);
      setUploadProgress(null);
      setUploadStage("");
    }
  };

  return (
    <div className="max-w-2xl mx-auto py-3 space-y-6">
      <Link
        href="/studio"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-cf-muted hover:text-cf-text transition-colors"
      >
        <ArrowLeft className="w-3.5 h-3.5" /> Back to Studio
      </Link>

      <div className="space-y-1.5">
        <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text">
          Import Source Media
        </h1>
        <p className="text-sm text-cf-muted">
          Original source video is never altered. Exports are non-destructive and resumable.
        </p>
      </div>

      {/* Numbered Workflow Strip */}
      <div className="grid grid-cols-3 gap-2 text-[11px] font-mono">
        {[
          { step: "01", text: "Select source mode", active: true },
          { step: "02", text: "Provide URL or video", active: true },
          { step: "03", text: "Open Clip Studio", active: false },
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

      {/* Mode Switcher */}
      <div className="grid grid-cols-3 gap-1.5 p-1.5 rounded-xl bg-cf-panel border border-cf-border">
        {[
          { id: "url", label: "Single URL", icon: Link2 },
          { id: "batch", label: "Batch URLs", icon: ListPlus },
          { id: "upload", label: "Local File", icon: UploadCloud },
        ].map((item) => {
          const Icon = item.icon;
          const active = mode === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setMode(item.id as "url" | "batch" | "upload")}
              className={`flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs sm:text-sm font-medium border transition-colors ${
                active
                  ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                  : "border-transparent text-cf-muted hover:text-cf-text hover:bg-cf-raised/50"
              }`}
            >
              <Icon className="w-4 h-4" />
              {item.label}
            </button>
          );
        })}
      </div>

      <Card className="p-5 sm:p-6">
        <form onSubmit={handleSubmit} className="space-y-5">
          {mode !== "batch" && (
            <div>
              <label className="cf-label">Project Title (Optional)</label>
              <input
                type="text"
                placeholder="e.g. Founders Podcast Ep. 42"
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                className="cf-input py-2.5"
              />
            </div>
          )}

          {mode === "url" && (
            <div>
              <label className="cf-label">YouTube / Podcast / Public Video URL</label>
              <input
                type="url"
                required
                placeholder="https://www.youtube.com/watch?v=..."
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                className="cf-input py-2.5 font-mono text-xs sm:text-sm"
              />
            </div>
          )}

          {mode === "batch" && (
            <div>
              <label className="cf-label">Multiple URLs (One per line)</label>
              <textarea
                rows={6}
                required
                placeholder={
                  "https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/watch?v=..."
                }
                value={batchUrls}
                onChange={(e) => setBatchUrls(e.target.value)}
                className="cf-input py-2.5 font-mono text-xs"
              />
            </div>
          )}

          {mode === "upload" && (
            <div>
              <label className="cf-label">Local Video Asset</label>
              <label
                className={`flex flex-col items-center justify-center w-full h-44 border-2 border-dashed rounded-xl cursor-pointer transition-colors p-6 text-center ${
                  file
                    ? "border-cf-accent/60 bg-cf-moss/55"
                    : "border-cf-border hover:border-cf-accent/60 bg-cf-deep"
                }`}
              >
                {file ? (
                  <div className="space-y-1.5">
                    <Film className="w-8 h-8 text-cf-accent mx-auto" />
                    <div className="text-sm font-semibold text-cf-text">{file.name}</div>
                    <div className="text-xs font-mono tabular-nums text-cf-muted">
                      {(file.size / (1024 * 1024)).toFixed(1)} MB
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <UploadCloud className="w-9 h-9 text-cf-dim mx-auto" />
                    <div className="text-sm font-medium text-cf-text">
                      Click to choose a local MP4, MOV, MKV, or WebM video
                    </div>
                    <div className="text-xs font-mono text-cf-dim">
                      Runs 100% locally on your machine
                    </div>
                  </div>
                )}
                <input
                  type="file"
                  accept="video/*"
                  onChange={(e) => setFile(e.target.files?.[0] || null)}
                  className="hidden"
                />
              </label>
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
            </div>
          )}

          <div className="flex justify-end pt-2 border-t border-cf-border">
            <Button type="submit" disabled={submitting} size="lg">
              {submitting ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
              {mode === "batch" ? "Import All URLs" : "Create & Open Studio"}
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}

export default function NewProjectPage() {
  return (
    <AuthGuard requireSubscription>
      <NewProjectContent />
    </AuthGuard>
  );
}
