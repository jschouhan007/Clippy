"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Trophy,
  X,
  Play,
  Pause,
  Download,
  Loader2,
  Sparkles,
  CheckCircle2,
  SlidersHorizontal,
} from "lucide-react";
import { api } from "@/lib/api";
import { CandidateClip, RenderJob } from "@/types";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";

interface VariantSpec {
  label: string;
  caption_style: string;
  visual_effect: string;
  style: string;
  hook_text?: string;
}

interface ABCompareModalProps {
  projectId: string;
  clip: CandidateClip;
  platform: string;
  onClose: () => void;
  onWinnerPicked?: (variant: {
    caption_style?: string;
    visual_effect?: string;
    style?: string;
  }) => void;
}

const DEFAULT_VARIANTS: VariantSpec[] = [
  {
    label: "Variant A · Bold Hook",
    caption_style: "bold_hook",
    visual_effect: "none",
    style: "clean",
  },
  {
    label: "Variant B · Kinetic Punch",
    caption_style: "hormozi",
    visual_effect: "vibrant",
    style: "punchy",
  },
  {
    label: "Variant C · Cinema Glow",
    caption_style: "default",
    visual_effect: "cinematic",
    style: "cinematic",
  },
];

export const ABCompareModal: React.FC<ABCompareModalProps> = ({
  projectId,
  clip,
  platform,
  onClose,
  onWinnerPicked,
}) => {
  const { toast } = useStudio();
  const [variants, setVariants] = useState<VariantSpec[]>(DEFAULT_VARIANTS);
  const [job, setJob] = useState<RenderJob | null>(null);
  const [launching, setLaunching] = useState(false);
  const [winnerLabel, setWinnerLabel] = useState<string | null>(null);
  const [syncPlaying, setSyncPlaying] = useState(false);
  const videoRefs = useRef<(HTMLVideoElement | null)[]>([]);

  useEffect(() => {
    if (!job || (job.status !== "pending" && job.status !== "running")) return;
    const timer = setInterval(async () => {
      try {
        const updated = await api.getJobStatus(job.id);
        setJob(updated);
        if (updated.status === "done") {
          toast.success("A/B variants rendered and ready to compare!");
        } else if (updated.status === "failed") {
          toast.error(updated.error || "A/B render failed");
        }
      } catch {
        // ignore transient poll errors
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [job, toast]);

  const handleLaunch = async () => {
    setLaunching(true);
    setWinnerLabel(null);
    try {
      const created = await api.startABVariants(projectId, clip.id, platform, variants);
      setJob(created);
      toast.info("Rendering A/B test variants in parallel...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start A/B test");
    } finally {
      setLaunching(false);
    }
  };

  const handleCancel = async () => {
    if (!job) return;
    try {
      const cancelled = await api.cancelJob(job.id);
      setJob(cancelled);
      toast.info("A/B test cancelled");
    } catch {
      toast.error("Could not cancel job");
    }
  };

  const handleToggleSyncPlay = () => {
    const els = videoRefs.current.filter(Boolean) as HTMLVideoElement[];
    if (els.length === 0) return;
    if (syncPlaying) {
      els.forEach((el) => el.pause());
      setSyncPlaying(false);
    } else {
      els.forEach((el) => {
        el.currentTime = 0;
        el.play().catch(() => {});
      });
      setSyncPlaying(true);
    }
  };

  const handlePickWinner = async (idx: number) => {
    const manifestVariant = job?.manifest?.variants?.[idx];
    const spec = variants[idx];
    const label = manifestVariant?.label || spec?.label || `Variant ${idx + 1}`;
    const captionStyle = manifestVariant?.caption_style || spec?.caption_style;
    const visualEffect = manifestVariant?.visual_effect || spec?.visual_effect;
    const fxStyle = manifestVariant?.fx_style || spec?.style;

    try {
      await api.markWinner(projectId, clip.id, {
        variant_label: label,
        caption_style: captionStyle,
        visual_effect: visualEffect,
        style_preset: fxStyle,
        platform,
      });
      setWinnerLabel(label);
      toast.success(`Picked "${label}" as Winner! Logged to Analytics & Ranking Engine.`);
      onWinnerPicked?.({
        caption_style: captionStyle,
        visual_effect: visualEffect,
        style: fxStyle,
      });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to record winner");
    }
  };

  const updateVariant = (idx: number, field: keyof VariantSpec, value: string) => {
    setVariants((prev) =>
      prev.map((v, i) => (i === idx ? { ...v, [field]: value } : v))
    );
  };

  const isRunning = job && (job.status === "pending" || job.status === "running");
  const isDone = job?.status === "done" && (job.output_paths?.length || 0) > 0;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-cf-panel border border-cf-border rounded-xl max-w-6xl w-full max-h-[92vh] flex flex-col overflow-hidden shadow-2xl">
        {/* Header */}
        <div className="px-6 py-4 border-b border-cf-border bg-cf-deep/75 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-cf-raised border border-cf-border text-cf-accent">
              <Trophy className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-bold tracking-tight text-cf-text">
                A/B Variant Studio ·{" "}
                <span className="font-mono text-cf-muted">Clip {clip.id}</span>
              </h3>
              <p className="text-xs text-cf-muted">
                Render multiple creative directions side-by-side and feed the winner back into the viral scorer.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-cf-dim hover:text-cf-text hover:bg-cf-raised transition-colors"
            aria-label="Close modal"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {!isDone && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h4 className="text-[11px] font-mono font-semibold uppercase tracking-wider text-cf-muted flex items-center gap-1.5">
                  <SlidersHorizontal className="w-3.5 h-3.5 text-cf-accent" />
                  Configure Variant Matrix ({variants.length} Variants)
                </h4>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {variants.map((v, idx) => (
                  <div
                    key={idx}
                    className="p-4 rounded-xl border border-cf-border bg-cf-deep/65 space-y-3"
                  >
                    <div>
                      <label className="cf-label">Variant Name</label>
                      <input
                        type="text"
                        value={v.label}
                        onChange={(e) => updateVariant(idx, "label", e.target.value)}
                        className="cf-input py-1.5 text-xs"
                      />
                    </div>

                    <div className="grid grid-cols-2 gap-2.5">
                      <div>
                        <label className="cf-label">Captions</label>
                        <select
                          value={v.caption_style}
                          onChange={(e) =>
                            updateVariant(idx, "caption_style", e.target.value)
                          }
                          className="cf-select py-1.5 text-xs"
                        >
                          <option value="default">Active Pill</option>
                          <option value="bold_hook">Bold Hook</option>
                          <option value="hormozi">Hormozi Pop</option>
                          <option value="mrbeast">MrBeast High-Energy</option>
                          <option value="karaoke_yellow">Karaoke Yellow</option>
                          <option value="karaoke_green">Karaoke Green</option>
                          <option value="clean_white">Clean White</option>
                          <option value="minimal">Minimal</option>
                          <option value="podcast">Podcast</option>
                        </select>
                      </div>
                      <div>
                        <label className="cf-label">Filter FX</label>
                        <select
                          value={v.visual_effect}
                          onChange={(e) =>
                            updateVariant(idx, "visual_effect", e.target.value)
                          }
                          className="cf-select py-1.5 text-xs"
                        >
                          <option value="none">None</option>
                          <option value="cinematic">Cinematic Lut</option>
                          <option value="vibrant">Vibrant Pop</option>
                          <option value="warm_vintage">Warm Vintage</option>
                          <option value="cinematic_vignette">Cinema Vignette</option>
                          <option value="vignette">Soft Vignette</option>
                          <option value="sharpen">Crisp Sharpen</option>
                          <option value="cool_blue">Cool Blue</option>
                          <option value="noir">Moody Noir B&amp;W</option>
                        </select>
                      </div>
                    </div>

                    <div>
                      <label className="cf-label">FX Energy</label>
                      <select
                        value={v.style}
                        onChange={(e) => updateVariant(idx, "style", e.target.value)}
                        className="cf-select py-1.5 text-xs"
                      >
                        <option value="clean">Clean</option>
                        <option value="punchy">Punchy</option>
                        <option value="cinematic">Cinematic</option>
                        <option value="chaotic">High Energy</option>
                      </select>
                    </div>

                    <div>
                      <label className="cf-label">Optional Custom Hook Burn-in</label>
                      <input
                        type="text"
                        placeholder="Auto-generated if empty"
                        value={v.hook_text || ""}
                        onChange={(e) => updateVariant(idx, "hook_text", e.target.value)}
                        className="cf-input py-1.5 text-xs"
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Job Progress */}
          {isRunning && job && (
            <div className="p-4 rounded-xl bg-cf-moss border border-cf-accent/35 space-y-2.5">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-xs font-semibold text-cf-text">
                  <Loader2 className="w-4 h-4 animate-spin text-cf-accent" />
                  <span>
                    {job.stage_message || `Rendering ${variants.length} A/B variants...`}
                  </span>
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-xs font-mono tabular-nums font-semibold text-cf-accent">
                    {Math.round(job.progress * 100)}%
                  </span>
                  <Button variant="danger" size="sm" onClick={handleCancel}>
                    Cancel
                  </Button>
                </div>
              </div>
              <Progress value={job.progress * 100} max={100} />
            </div>
          )}

          {job?.status === "failed" && (
            <div className="p-4 rounded-xl bg-cf-error/10 border border-cf-error/35 text-xs font-mono text-cf-error">
              {job.error || "A/B test failed."}
            </div>
          )}

          {/* Side-by-Side Results */}
          {isDone && job && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="text-xs text-cf-muted">
                  Watch all variants side-by-side and choose which style performed best.
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleToggleSyncPlay}
                  >
                    {syncPlaying ? (
                      <Pause className="w-3.5 h-3.5" />
                    ) : (
                      <Play className="w-3.5 h-3.5" />
                    )}
                    {syncPlaying ? "Pause Sync" : "Play All Synced"}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setJob(null);
                      setSyncPlaying(false);
                    }}
                  >
                    Re-configure
                  </Button>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {job.output_paths.map((_, idx) => {
                  const meta = job.manifest?.variants?.[idx] || variants[idx];
                  const label = meta?.label || `Variant ${idx + 1}`;
                  const isWinner = winnerLabel === label;
                  return (
                    <div
                      key={idx}
                      className={`rounded-xl border overflow-hidden flex flex-col transition-colors ${
                        isWinner
                          ? "border-cf-accent ring-1 ring-cf-accent/40 bg-cf-moss/55"
                          : "border-cf-border bg-cf-deep"
                      }`}
                    >
                      <div className="px-3.5 py-2.5 border-b border-cf-border flex items-center justify-between gap-2 bg-cf-panel/60">
                        <span className="text-xs font-semibold text-cf-text truncate">
                          {label}
                        </span>
                        {isWinner && (
                          <span className="cf-badge-mono bg-cf-moss border-cf-accent/40 text-cf-accent font-semibold shrink-0">
                            <CheckCircle2 className="w-3 h-3" /> Winner
                          </span>
                        )}
                      </div>

                      <div
                        className={`bg-black flex items-center justify-center max-h-[340px] border-b border-cf-border ${
                          ["youtube", "twitter", "landscape"].includes(platform)
                            ? "aspect-video"
                            : ["instagram_post", "linkedin", "square"].includes(platform)
                            ? "aspect-square"
                            : "aspect-[9/16]"
                        }`}
                      >
                        <video
                          ref={(el) => {
                            videoRefs.current[idx] = el;
                          }}
                          src={api.getDownloadUrl(job.id, idx)}
                          controls
                          playsInline
                          className="w-full h-full object-contain"
                        />
                      </div>

                      <div className="p-3 space-y-2.5">
                        <div className="flex flex-wrap gap-1.5 text-[10px]">
                          <span className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted">
                            Caption: {meta?.caption_style || "default"}
                          </span>
                          <span className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted">
                            FX: {meta?.visual_effect || "none"}
                          </span>
                        </div>

                        <div className="flex items-center gap-2">
                          <Button
                            size="sm"
                            variant={isWinner ? "primary" : "secondary"}
                            onClick={() => handlePickWinner(idx)}
                            className="flex-1"
                          >
                            <Trophy className="w-3.5 h-3.5" />
                            {isWinner ? "Selected Winner" : "Pick Winner"}
                          </Button>
                          <a
                            href={api.getDownloadUrl(job.id, idx)}
                            download={`ab_${clip.id}_v${idx + 1}.mp4`}
                            className="p-2 rounded-lg bg-cf-panel border border-cf-border hover:bg-cf-raised text-cf-muted hover:text-cf-accent transition-colors"
                            title="Download variant"
                            aria-label="Download variant"
                          >
                            <Download className="w-3.5 h-3.5" />
                          </a>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-cf-border flex items-center justify-end gap-3 bg-cf-deep/75">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          {!isDone && (
            <Button onClick={handleLaunch} disabled={launching || Boolean(isRunning)}>
              {launching || isRunning ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
              Generate A/B Variants
            </Button>
          )}
        </div>
      </div>
    </div>
  );
};
