"use client";

import React, { useState } from "react";
import { Archive, Download, Film, FolderOpen, Copy, CheckCircle2, Smartphone, Youtube } from "lucide-react";
import { api } from "@/lib/api";
import { CandidateClip, RenderJob } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";
import { SendToPhoneModal, SendToPhoneTarget } from "@/components/studio/SendToPhoneModal";
import { YouTubePostModal, YouTubePostTarget } from "@/components/studio/YouTubePostModal";
import { SmartDownloadButton } from "@/components/studio/SmartDownloadButton";

interface ExportBundlePanelProps {
  latestJob: RenderJob | null;
  clips: CandidateClip[];
}

export const ExportBundlePanel: React.FC<ExportBundlePanelProps> = ({
  latestJob,
  clips,
}) => {
  const { toast } = useStudio();
  const [phoneTarget, setPhoneTarget] = useState<SendToPhoneTarget | null>(null);
  const [youtubeTarget, setYoutubeTarget] = useState<YouTubePostTarget | null>(null);
  const hasDoneRender = Boolean(
    latestJob && latestJob.status === "done" && latestJob.output_paths.length > 0
  );

  const handleReveal = async (filePath: string) => {
    const desktop = (window as unknown as {
      clipcatDesktop?: { revealInFolder?: (p: string) => Promise<void> };
    }).clipcatDesktop;
    if (desktop?.revealInFolder) {
      await desktop.revealInFolder(filePath);
      return;
    }
    try {
      await navigator.clipboard.writeText(filePath);
      toast.success("Copied local file path to clipboard");
    } catch {
      toast.info(filePath);
    }
  };

  return (
    <div className="space-y-6">
      {/* Offline ZIP Bundle */}
      <Card className="p-5 sm:p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-cf-accent/35 bg-gradient-to-br from-cf-moss/60 to-cf-panel">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-bold text-cf-text">
            <Archive className="w-4 h-4 text-cf-accent" />
            Offline Export Bundle (.ZIP)
          </div>
          <p className="text-xs text-cf-muted">
            Download all rendered vertical MP4 clips, matching SRT/ASS subtitles, and JSON manifest in one local archive.
          </p>
        </div>
        {hasDoneRender && latestJob ? (
          <a href={api.getExportZipUrl(latestJob.id)} download>
            <Button>
              <Archive className="w-4 h-4" />
              Download ZIP Bundle ({latestJob.output_paths.length} clips)
            </Button>
          </a>
        ) : (
          <Button disabled variant="secondary">
            Render Clips First
          </Button>
        )}
      </Card>

      {/* Individual Rendered Files */}
      <Card className="p-5 sm:p-6 space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-cf-text flex items-center gap-2">
            <Film className="w-4 h-4 text-cf-accent" />
            Rendered Local Clips
          </h3>
          {hasDoneRender && latestJob?.manifest?.encoder && (
            <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent">
              <CheckCircle2 className="w-3 h-3" /> {latestJob.manifest.encoder}
            </span>
          )}
        </div>

        {!hasDoneRender || !latestJob ? (
          <div className="py-12 text-center text-xs text-cf-muted border border-dashed border-cf-border rounded-2xl">
            No completed clips yet. Run AI Autopilot or Batch Render on the{" "}
            <strong>Clips &amp; Studio</strong> tab.
          </div>
        ) : (
          <div className="divide-y divide-cf-border">
            {latestJob.output_paths.map((filePath, idx) => {
              const manifestClip =
                latestJob.manifest?.clips?.[idx] ||
                latestJob.manifest?.variants?.[idx];
              const match = clips.find((c) => c.id === manifestClip?.clip_id) || clips[idx];
              const fileName = filePath.split(/[\\/]/).pop() || `clip_${idx + 1}.mp4`;
              return (
                <div
                  key={filePath}
                  className="py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="font-semibold text-cf-text truncate">
                      Clip #{idx + 1} · {fileName}
                    </div>
                    {match?.text && (
                      <p className="text-[11px] text-cf-muted line-clamp-1">{match.text}</p>
                    )}
                    <div className="text-[11px] font-mono text-cf-dim truncate">{filePath}</div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => handleReveal(filePath)}
                      title="Open in folder or copy local path"
                    >
                      <FolderOpen className="w-3.5 h-3.5" />
                      <Copy className="w-3 h-3" />
                      Locate
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        setPhoneTarget({
                          jobId: latestJob.id,
                          clipIndex: idx,
                          title: manifestClip?.label || match?.hook_caption || `Clip #${idx + 1}`,
                          defaultCaption: match?.hook_caption || match?.text?.slice(0, 220) || "",
                        })
                      }
                      title="Upload byte-identical MP4 to SendToPhone PWA"
                    >
                      <Smartphone className="w-3.5 h-3.5 text-cf-accent" /> Send to phone
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        setYoutubeTarget({
                          jobId: latestJob.id,
                          clipIndex: idx,
                          title: manifestClip?.label || match?.hook_caption || `Clip #${idx + 1}`,
                          defaultCaption: match?.hook_caption || match?.text?.slice(0, 220) || "",
                          sourceStudio: "Studio 1",
                        })
                      }
                      title="Publish MP4 directly to YouTube"
                    >
                      <Youtube className="w-3.5 h-3.5 text-red-400" /> YouTube
                    </Button>
                    <SmartDownloadButton
                      sourceUrl={api.getDownloadUrl(latestJob.id, idx)}
                      fileName={fileName}
                      studio="studio1"
                      label="MP4"
                      title="Save into ClipCat Clips/Studio 1/"
                      className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
      {phoneTarget && (
        <SendToPhoneModal target={phoneTarget} onClose={() => setPhoneTarget(null)} />
      )}
      {youtubeTarget && (
        <YouTubePostModal target={youtubeTarget} onClose={() => setYoutubeTarget(null)} />
      )}
    </div>
  );
};
