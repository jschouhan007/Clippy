"use client";

import React from "react";
import { CandidateClip, SceneBoundary } from "@/types";
import { Film, Scissors } from "lucide-react";

interface TimelineBarProps {
  duration: number;
  currentTime: number;
  clips: CandidateClip[];
  scenes: SceneBoundary[];
  activeClipId?: string | null;
  onSeek: (time: number) => void;
  onSelectClip?: (clip: CandidateClip) => void;
}

const CLIP_COLORS = [
  "bg-cf-accent/30 border-cf-accent/80 text-cf-text",
  "bg-emerald-500/30 border-emerald-400/75 text-cf-text",
  "bg-teal-500/30 border-teal-400/75 text-cf-text",
  "bg-lime-500/25 border-lime-400/75 text-cf-text",
  "bg-cf-raised border-cf-accent/65 text-cf-accent",
];

function fmtTime(s: number) {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

export const TimelineBar: React.FC<TimelineBarProps> = ({
  duration,
  currentTime,
  clips,
  scenes,
  activeClipId,
  onSeek,
  onSelectClip,
}) => {
  const total = Math.max(1, duration || 1);

  const handleBarClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    onSeek(ratio * total);
  };

  const playheadPct = Math.max(0, Math.min(100, (currentTime / total) * 100));

  return (
    <div className="rounded-lg border border-cf-border bg-cf-deep p-3 space-y-2 select-none">
      <div className="flex items-center justify-between text-[11px] text-cf-muted">
        <span className="flex items-center gap-1.5 font-semibold text-cf-text">
          <Scissors className="w-3.5 h-3.5 text-cf-accent" />
          Interactive Studio Timeline
        </span>
        <div className="flex items-center gap-3 font-mono tabular-nums">
          {scenes.length > 0 && (
            <span className="flex items-center gap-1 text-[10px] text-cf-dim">
              <Film className="w-3 h-3" />
              {scenes.length} scenes
            </span>
          )}
          <span className="text-cf-accent font-semibold">
            {fmtTime(currentTime)} / {fmtTime(total)}
          </span>
        </div>
      </div>

      {/* Main Scrub Track */}
      <div
        onClick={handleBarClick}
        className="relative h-12 rounded-md bg-cf-bg border border-cf-border cursor-pointer overflow-hidden"
        title="Click anywhere to seek"
      >
        {/* Scene Cut Markers */}
        {scenes.map((scene, i) => {
          if (i === 0) return null;
          const leftPct = (scene.start / total) * 100;
          return (
            <div
              key={`sc-${i}`}
              style={{ left: `${leftPct}%` }}
              title={`Scene cut at ${fmtTime(scene.start)}`}
              className="absolute top-0 bottom-0 w-px bg-cf-dim/45 pointer-events-none"
            />
          );
        })}

        {/* Discovered Clip Blocks */}
        {clips.map((clip, idx) => {
          const left = (clip.start / total) * 100;
          const width = Math.max(1.2, ((clip.end - clip.start) / total) * 100);
          const color = CLIP_COLORS[idx % CLIP_COLORS.length];
          const isSelected = activeClipId === clip.id;
          return (
            <button
              key={clip.id}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onSeek(clip.start);
                onSelectClip?.(clip);
              }}
              style={{ left: `${left}%`, width: `${width}%` }}
              title={`#${idx + 1} (${clip.duration}s): ${clip.text?.slice(0, 80) || ""}`}
              className={`absolute top-1.5 bottom-1.5 rounded border text-[10px] font-mono font-bold flex items-center justify-center truncate px-1 transition-all ${color} ${
                isSelected
                  ? "ring-2 ring-cf-accent shadow-sm z-10"
                  : "hover:brightness-110"
              }`}
            >
              #{idx + 1}
            </button>
          );
        })}

        {/* Playhead Needle */}
        <div
          style={{ left: `${playheadPct}%` }}
          className="absolute top-0 bottom-0 w-0.5 bg-cf-error shadow-[0_0_8px_rgba(246,140,122,0.85)] z-20 pointer-events-none"
        >
          <div className="w-2.5 h-2.5 -ml-[4px] -mt-0.5 rounded-full bg-cf-error" />
        </div>
      </div>

      {/* Scene chapters quick-jump strip */}
      {scenes.length > 1 && (
        <div className="flex items-center gap-1 overflow-x-auto pb-0.5">
          <span className="text-[10px] font-mono text-cf-dim shrink-0 pr-1">
            Chapters:
          </span>
          {scenes.slice(0, 12).map((sc, i) => (
            <button
              key={i}
              type="button"
              onClick={() => onSeek(sc.start)}
              className="shrink-0 px-2 py-0.5 rounded text-[10px] font-mono tabular-nums bg-cf-panel hover:bg-cf-raised text-cf-muted hover:text-cf-accent border border-cf-border transition-colors"
            >
              {fmtTime(sc.start)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
