"use client";

import React, { useEffect, useRef, useState } from "react";
import { Play, Pause, Scissors, RotateCcw, Clock, CheckCircle2 } from "lucide-react";
import { Button } from "@/components/ui/button";

export interface TrimRange {
  start: number;
  end: number;
  duration: number;
  isTrimmed: boolean;
}

interface PreProcessTrimmerProps {
  videoSrc?: string | null;
  fileName: string;
  fileSizeBytes?: number;
  knownDuration?: number | null;
  thumbnailUrl?: string | null;
  subtitle?: string | null;
  onRangeChange: (range: TrimRange) => void;
}

export function formatTimecode(sec: number): string {
  const safe = Math.max(0, Math.floor(sec));
  const hrs = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const rem = safe % 60;
  if (hrs > 0) {
    return `${hrs}:${mins.toString().padStart(2, "0")}:${rem.toString().padStart(2, "0")}`;
  }
  return `${mins.toString().padStart(2, "0")}:${rem.toString().padStart(2, "0")}`;
}

function parseTimecode(raw: string): number | null {
  const cleaned = raw.trim();
  if (!cleaned) return null;
  if (/^\d+(\.\d+)?$/.test(cleaned)) {
    return Math.max(0, parseFloat(cleaned));
  }
  const parts = cleaned.split(":").map((p) => Number(p));
  if (parts.some((n) => Number.isNaN(n) || n < 0)) return null;
  if (parts.length === 2) {
    return parts[0] * 60 + parts[1];
  }
  if (parts.length === 3) {
    return parts[0] * 3600 + parts[1] * 60 + parts[2];
  }
  return null;
}

export const PreProcessTrimmer: React.FC<PreProcessTrimmerProps> = ({
  videoSrc,
  fileName,
  fileSizeBytes,
  knownDuration,
  thumbnailUrl,
  subtitle,
  onRangeChange,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [duration, setDuration] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [previewingRange, setPreviewingRange] = useState(false);
  const [videoFailed, setVideoFailed] = useState(false);

  const [trimStart, setTrimStart] = useState(0);
  const [trimEnd, setTrimEnd] = useState(0);
  const [startInput, setStartInput] = useState("00:00");
  const [endInput, setEndInput] = useState("00:00");

  const emitChange = (s: number, e: number, dur: number) => {
    const isTrimmed = dur > 0 && (s > 0.5 || e < dur - 0.5);
    onRangeChange({
      start: Number(s.toFixed(2)),
      end: Number(e.toFixed(2)),
      duration: Number(dur.toFixed(2)),
      isTrimmed,
    });
  };

  const applyInitialDuration = (dur: number) => {
    setDuration(dur);
    setTrimStart(0);
    setTrimEnd(dur);
    setStartInput(formatTimecode(0));
    setEndInput(formatTimecode(dur));
    emitChange(0, dur, dur);
  };

  const handleLoadedMetadata = () => {
    const vid = videoRef.current;
    if (!vid) return;
    const dur = Number.isFinite(vid.duration) && vid.duration > 0 ? vid.duration : 0;
    if (dur > 0) {
      applyInitialDuration(dur);
    }
  };

  useEffect(() => {
    setCurrentTime(0);
    setIsPlaying(false);
    setPreviewingRange(false);
    setVideoFailed(false);
    if (knownDuration && knownDuration > 0) {
      applyInitialDuration(knownDuration);
    } else {
      setDuration(0);
      setTrimStart(0);
      setTrimEnd(0);
      setStartInput("00:00");
      setEndInput("00:00");
    }
  }, [videoSrc, knownDuration]);

  const updateStart = (rawStart: number) => {
    if (duration <= 0) return;
    const minGap = Math.min(2, duration * 0.1);
    const nextStart = Math.max(0, Math.min(rawStart, trimEnd - minGap));
    setTrimStart(nextStart);
    setStartInput(formatTimecode(nextStart));
    emitChange(nextStart, trimEnd, duration);
  };

  const updateEnd = (rawEnd: number) => {
    if (duration <= 0) return;
    const minGap = Math.min(2, duration * 0.1);
    const nextEnd = Math.min(duration, Math.max(rawEnd, trimStart + minGap));
    setTrimEnd(nextEnd);
    setEndInput(formatTimecode(nextEnd));
    emitChange(trimStart, nextEnd, duration);
  };

  const handleResetFull = () => {
    if (duration <= 0) return;
    setTrimStart(0);
    setTrimEnd(duration);
    setStartInput(formatTimecode(0));
    setEndInput(formatTimecode(duration));
    emitChange(0, duration, duration);
  };

  const handlePreviewSelection = () => {
    const vid = videoRef.current;
    if (!vid || duration <= 0) return;
    vid.currentTime = trimStart;
    setCurrentTime(trimStart);
    setPreviewingRange(true);
    vid.play().catch(() => {});
  };

  const togglePlay = () => {
    const vid = videoRef.current;
    if (!vid) return;
    setPreviewingRange(false);
    if (vid.paused) {
      vid.play().catch(() => {});
    } else {
      vid.pause();
    }
  };

  const selectedDuration = Math.max(0, trimEnd - trimStart);
  const isTrimmed = duration > 0 && (trimStart > 0.5 || trimEnd < duration - 0.5);
  const savedPct =
    duration > 0 ? Math.max(0, Math.round((1 - selectedDuration / duration) * 100)) : 0;

  const startPct = duration > 0 ? (trimStart / duration) * 100 : 0;
  const widthPct = duration > 0 ? Math.max(1, ((trimEnd - trimStart) / duration) * 100) : 100;

  return (
    <div className="rounded-2xl border border-cf-border bg-cf-deep/85 p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-semibold text-cf-text">
            <span className="p-1.5 rounded-lg bg-cf-moss border border-cf-accent/35 text-cf-accent shrink-0">
              <Scissors className="w-3.5 h-3.5" />
            </span>
            <span className="truncate">{fileName}</span>
            {subtitle && (
              <span className="cf-badge-mono text-[10px] bg-cf-panel border-cf-border text-cf-accent shrink-0">
                {subtitle}
              </span>
            )}
            {fileSizeBytes ? (
              <span className="font-mono text-[11px] text-cf-dim shrink-0">
                ({(fileSizeBytes / (1024 * 1024)).toFixed(1)} MB)
              </span>
            ) : null}
          </div>
          <p className="text-[11px] text-cf-muted mt-1">
            Select a specific time range before processing so downloading, transcription &amp; clipping only run on the portion you want.
          </p>
        </div>

        {duration > 0 && videoSrc && !videoFailed && (
          <div className="flex items-center gap-1.5">
            <Button type="button" size="sm" variant="secondary" onClick={togglePlay}>
              {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
              {isPlaying ? "Pause" : "Play"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={handlePreviewSelection}
              title="Play only your trimmed selection"
            >
              Preview Range
            </Button>
            {isTrimmed && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={handleResetFull}
                title="Reset to full video"
              >
                <RotateCcw className="w-3.5 h-3.5" /> Full
              </Button>
            )}
          </div>
        )}
        {duration > 0 && (!videoSrc || videoFailed) && isTrimmed && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={handleResetFull}
            title="Reset to full video"
          >
            <RotateCcw className="w-3.5 h-3.5" /> Full
          </Button>
        )}
      </div>

      {/* Video / Thumbnail Preview */}
      {videoSrc && !videoFailed ? (
        <div className="relative bg-black rounded-2xl overflow-hidden border border-cf-border aspect-video max-h-[290px] flex items-center justify-center shadow-inner">
          <video
            ref={videoRef}
            src={videoSrc}
            poster={thumbnailUrl || undefined}
            controls
            playsInline
            preload="metadata"
            onLoadedMetadata={handleLoadedMetadata}
            onError={() => setVideoFailed(true)}
            onPlay={() => setIsPlaying(true)}
            onPause={() => setIsPlaying(false)}
            onTimeUpdate={(e) => {
              const t = e.currentTarget.currentTime;
              setCurrentTime(t);
              if (previewingRange && t >= trimEnd) {
                e.currentTarget.pause();
                setPreviewingRange(false);
              }
            }}
            className="w-full h-full object-contain"
          />
        </div>
      ) : thumbnailUrl ? (
        <div className="relative bg-black rounded-2xl overflow-hidden border border-cf-border aspect-video max-h-[240px] flex items-center justify-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={thumbnailUrl} alt={fileName} className="w-full h-full object-cover opacity-85" />
          <div className="absolute bottom-2.5 right-2.5 px-3 py-1 rounded-full bg-black/80 text-white font-mono text-[11px] border border-white/15">
            Duration: {formatTimecode(duration)}
          </div>
        </div>
      ) : null}

      {duration > 0 && (
        <div className="space-y-3">
          {/* Visual Selected Range Bar */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px] font-mono tabular-nums text-cf-dim">
              <span>Playhead: {formatTimecode(currentTime)}</span>
              <span>Total: {formatTimecode(duration)}</span>
            </div>
            <div className="relative h-3.5 rounded-full bg-cf-panel border border-cf-border overflow-hidden">
              <div
                className="absolute top-0 bottom-0 bg-cf-accent/35 border-x-2 border-cf-accent transition-all duration-100"
                style={{ left: `${startPct}%`, width: `${widthPct}%` }}
              />
              <div
                className="absolute top-0 bottom-0 w-0.5 bg-white shadow-[0_0_6px_rgba(255,255,255,0.9)]"
                style={{ left: `${(currentTime / duration) * 100}%` }}
              />
            </div>
          </div>

          {/* Start / End Sliders + Exact Time Inputs */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="p-3.5 rounded-2xl bg-cf-panel border border-cf-border space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="text-[11px] font-mono uppercase font-semibold text-cf-muted">
                  Start Time (In)
                </label>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => updateStart(currentTime)}
                    className="px-2.5 py-0.5 rounded-full text-[10px] font-mono bg-cf-raised border border-cf-border text-cf-accent hover:border-cf-accent/60 transition-colors"
                  >
                    Use Playhead
                  </button>
                  <input
                    type="text"
                    value={startInput}
                    onChange={(e) => setStartInput(e.target.value)}
                    onBlur={() => {
                      const parsed = parseTimecode(startInput);
                      if (parsed !== null) updateStart(parsed);
                      else setStartInput(formatTimecode(trimStart));
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        const parsed = parseTimecode(startInput);
                        if (parsed !== null) updateStart(parsed);
                      }
                    }}
                    aria-label="Trim start timecode"
                    className="w-20 px-2 py-0.5 rounded-lg bg-cf-deep border border-cf-border font-mono text-xs text-cf-text text-center"
                  />
                </div>
              </div>
              <input
                type="range"
                min={0}
                max={duration}
                step={0.5}
                value={trimStart}
                onChange={(e) => {
                  const val = parseFloat(e.target.value);
                  updateStart(val);
                  if (videoRef.current) videoRef.current.currentTime = val;
                }}
                aria-label="Trim start slider"
                className="w-full accent-cf-accent cursor-pointer h-1.5 bg-cf-raised rounded-lg"
              />
            </div>

            <div className="p-3.5 rounded-2xl bg-cf-panel border border-cf-border space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="text-[11px] font-mono uppercase font-semibold text-cf-muted">
                  End Time (Out)
                </label>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => updateEnd(currentTime)}
                    className="px-2.5 py-0.5 rounded-full text-[10px] font-mono bg-cf-raised border border-cf-border text-cf-accent hover:border-cf-accent/60 transition-colors"
                  >
                    Use Playhead
                  </button>
                  <input
                    type="text"
                    value={endInput}
                    onChange={(e) => setEndInput(e.target.value)}
                    onBlur={() => {
                      const parsed = parseTimecode(endInput);
                      if (parsed !== null) updateEnd(parsed);
                      else setEndInput(formatTimecode(trimEnd));
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        const parsed = parseTimecode(endInput);
                        if (parsed !== null) updateEnd(parsed);
                      }
                    }}
                    aria-label="Trim end timecode"
                    className="w-20 px-2 py-0.5 rounded-lg bg-cf-deep border border-cf-border font-mono text-xs text-cf-text text-center"
                  />
                </div>
              </div>
              <input
                type="range"
                min={0}
                max={duration}
                step={0.5}
                value={trimEnd}
                onChange={(e) => {
                  const val = parseFloat(e.target.value);
                  updateEnd(val);
                  if (videoRef.current) videoRef.current.currentTime = val;
                }}
                aria-label="Trim end slider"
                className="w-full accent-cf-accent cursor-pointer h-1.5 bg-cf-raised rounded-lg"
              />
            </div>
          </div>

          {/* Selection Status Summary */}
          <div
            className={`px-4 py-3 rounded-2xl border text-xs flex flex-wrap items-center justify-between gap-2 ${
              isTrimmed
                ? "bg-cf-moss/70 border-cf-accent/40 text-cf-text"
                : "bg-cf-panel border-cf-border text-cf-muted"
            }`}
          >
            <div className="flex items-center gap-2">
              {isTrimmed ? (
                <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0" />
              ) : (
                <Clock className="w-4 h-4 text-cf-dim shrink-0" />
              )}
              <span>
                {isTrimmed ? (
                  <>
                    Trimmed Selection:{" "}
                    <strong className="font-mono text-cf-accent">
                      {formatTimecode(trimStart)} → {formatTimecode(trimEnd)}
                    </strong>{" "}
                    ({formatTimecode(selectedDuration)} out of {formatTimecode(duration)})
                  </>
                ) : (
                  <>
                    Full video selected ({formatTimecode(duration)}). Move sliders or click{" "}
                    <strong>Use Playhead</strong> to trim a shorter section.
                  </>
                )}
              </span>
            </div>
            {isTrimmed && savedPct > 0 && (
              <span className="cf-badge-mono text-[11px] bg-cf-panel border-cf-accent/35 font-semibold text-cf-accent">
                ~{savedPct}% less video to process
              </span>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
