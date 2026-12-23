"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { X, Loader2, Lock, Users, User, Sparkles, AlertTriangle, Save, RotateCcw, Eye, Download, Play, Pause } from "lucide-react";
import { api } from "@/lib/api";
import { CharacterFocusPlan, CropKeyframe, CropOverride, CropPreviewResponse } from "@/types";
import { Button } from "@/components/ui/button";
import { TunnelVideo } from "@/components/ui/TunnelMedia";
import { useStudio } from "@/components/providers/StudioProvider";

interface LiveCropPreviewModalProps {
  projectId: string;
  clipId: string;
  clipStart: number;
  clipEnd: number;
  platform: string;
  initialFramingMode?: string;
  characterFocus?: CharacterFocusPlan;
  onFramingModeChange?: (mode: string) => void;
  onClose: () => void;
}

const FRAMING_MODES: { value: CropOverride["framing_mode"]; label: string; desc: string }[] = [
  { value: "auto", label: "Auto Smart", desc: "Crop + blurred fit on wide scenes" },
  { value: "single_speaker", label: "Vertical Crop Only", desc: "Full-bleed active speaker crop" },
  { value: "interview_split", label: "Split Screen", desc: "Stack 2 speakers top & bottom" },
  { value: "blurred_fit", label: "Blurred Fit", desc: "Keep full wide frame over blur" },
  { value: "center", label: "Center Lock", desc: "Fixed center crop" },
];

function evaluateCropAt(
  keyframes: CropKeyframe[],
  t: number,
  sw: number,
  sh: number,
  cw: number,
  ch: number
): { x: number; y: number } {
  const maxX = Math.max(0, sw - cw);
  const maxY = Math.max(0, sh - ch);
  if (!keyframes.length) {
    return { x: Math.round(maxX / 2), y: Math.round(maxY / 2) };
  }
  if (keyframes.length === 1) {
    return {
      x: Math.max(0, Math.min(maxX, keyframes[0].crop_x)),
      y: Math.max(0, Math.min(maxY, keyframes[0].crop_y)),
    };
  }
  const kfs = [...keyframes].sort((a, b) => a.t - b.t);
  const denseMode = kfs.length >= 3;
  const evalAxis = (attr: "crop_x" | "crop_y"): number => {
    if (t <= kfs[0].t) return kfs[0][attr];
    for (let i = 0; i < kfs.length - 1; i++) {
      const t0 = kfs[i].t;
      const t1 = kfs[i + 1].t;
      const v0 = kfs[i][attr];
      const v1 = kfs[i + 1][attr];
      if (t <= t1) {
        const dt = t1 - t0;
        const isCut =
          Boolean(kfs[i + 1].is_cut) ||
          (Boolean(kfs[i].is_cut) && dt <= 0.05) ||
          (Math.abs(v1 - v0) > 180 && dt <= 0.35);
        if (dt <= 0 || v0 === v1 || isCut) return v0;
        const panDur = denseMode && dt <= 1.5 ? dt : Math.min(dt, 0.25);
        if (panDur < dt - 0.05) {
          if (t <= t0 + panDur) return v0 + (v1 - v0) * ((t - t0) / panDur);
          return v1;
        }
        return v0 + (v1 - v0) * ((t - t0) / dt);
      }
    }
    return kfs[kfs.length - 1][attr];
  };
  return {
    x: Math.max(0, Math.min(maxX, Math.round(evalAxis("crop_x")))),
    y: Math.max(0, Math.min(maxY, Math.round(evalAxis("crop_y")))),
  };
}

export const LiveCropPreviewModal: React.FC<LiveCropPreviewModalProps> = ({
  projectId,
  clipId,
  clipStart,
  clipEnd,
  platform,
  initialFramingMode,
  characterFocus,
  onFramingModeChange,
  onClose,
}) => {
  const { toast } = useStudio();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [preview, setPreview] = useState<CropPreviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const mappedInitial =
    initialFramingMode === "cropped"
      ? "single_speaker"
      : ((initialFramingMode as CropOverride["framing_mode"]) || "auto");

  const [sampleIdx, setSampleIdx] = useState(0);
  const [playT, setPlayT] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [framingMode, setFramingMode] = useState<CropOverride["framing_mode"]>(mappedInitial);
  const [targetFaceIndex, setTargetFaceIndex] = useState<number | null>(null);
  const [lockX, setLockX] = useState<number | null>(null);
  const [biasX, setBiasX] = useState<number>(0);
  const [showDebugOverlay, setShowDebugOverlay] = useState(true);

  const loadPreview = async (modeOverride?: CropOverride["framing_mode"]) => {
    try {
      setLoading(true);
      const data = await api.getCropPreview(
        projectId,
        clipId,
        platform,
        modeOverride ?? mappedInitial
      );
      setPreview(data);
      if (!modeOverride && data.override && data.override.framing_mode) {
        setFramingMode(data.override.framing_mode);
        setTargetFaceIndex(data.override.target_face_index ?? null);
        setLockX(data.override.lock_x ?? null);
        setBiasX(data.override.focal_bias_x ?? 0);
      }
      setSampleIdx(0);
      setPlayT(0);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to inspect crop preview");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPreview();
  }, [projectId, clipId, platform]);

  const obsList = useMemo(() => preview?.observations ?? [], [preview?.observations]);
  const currentObs = obsList[sampleIdx];

  useEffect(() => {
    if (!isPlaying) return;
    let rafId = 0;
    const tick = () => {
      const v = videoRef.current;
      if (v) {
        if (v.currentTime >= clipEnd || v.paused) {
          if (v.currentTime >= clipEnd) {
            v.pause();
            v.currentTime = clipStart;
            setPlayT(0);
            setSampleIdx(0);
          }
          setIsPlaying(false);
          return;
        }
        const rel = Math.max(0, v.currentTime - clipStart);
        setPlayT(rel);
        if (obsList.length > 0) {
          let bestIdx = 0;
          let bestDist = Infinity;
          for (let i = 0; i < obsList.length; i++) {
            const d = Math.abs(obsList[i].t - rel);
            if (d < bestDist) {
              bestDist = d;
              bestIdx = i;
            }
          }
          setSampleIdx(bestIdx);
        }
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [isPlaying, clipStart, clipEnd, obsList]);

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      if (v.currentTime < clipStart || v.currentTime >= clipEnd - 0.05) {
        v.currentTime = clipStart;
      }
      v.play().then(() => setIsPlaying(true)).catch(() => {});
    } else {
      v.pause();
      setIsPlaying(false);
    }
  };

  const handleScrubSample = (idx: number) => {
    setSampleIdx(idx);
    const obs = obsList[idx];
    if (obs) {
      setPlayT(obs.t);
      if (videoRef.current) {
        videoRef.current.pause();
        setIsPlaying(false);
        videoRef.current.currentTime = clipStart + obs.t;
      }
    }
  };

  const handleSave = async () => {
    try {
      setSaving(true);
      await api.saveCropOverride(projectId, clipId, {
        framing_mode: framingMode,
        target_face_index: targetFaceIndex,
        lock_x: lockX,
        focal_bias_x: biasX,
      });
      onFramingModeChange?.(framingMode === "single_speaker" ? "cropped" : framingMode);
      toast.success("Crop framing override saved! Applied on next render.");
      await loadPreview(framingMode);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save override");
    } finally {
      setSaving(false);
    }
  };

  const handleReset = async () => {
    setFramingMode("auto");
    setTargetFaceIndex(null);
    setLockX(null);
    setBiasX(0);
    try {
      await api.saveCropOverride(projectId, clipId, {
        framing_mode: "auto",
        target_face_index: null,
        lock_x: null,
        focal_bias_x: 0,
      });
      toast.info("Reset crop to automatic smart tracking.");
      await loadPreview();
    } catch {
      // ignore
    }
  };

  // Compute displayed crop rectangle aligned 1:1 to exact video resolution
  const sw = preview?.source_width || 1920;
  const sh = preview?.source_height || 1080;
  const cw = preview?.crop_width || 608;
  const ch = preview?.crop_height || 1080;
  const actualShotLayout = currentObs?.shot_layout || "crop";
  const activeTimeRel = isPlaying ? playT : (currentObs?.t ?? playT);
  const kfs = preview?.keyframes || [];
  const interpCrop = kfs.length > 0
    ? evaluateCropAt(kfs, activeTimeRel, sw, sh, cw, ch)
    : (currentObs?.actual_crop_box || preview?.crop_box || { x: Math.round((sw - cw) / 2), y: 0 });
  const rawX = lockX !== null ? lockX : ((actualShotLayout === "padded" ? 0 : interpCrop.x) + biasX);
  const clampedX = Math.max(0, Math.min(sw - cw, Math.round(rawX)));
  const rawY = Math.max(0, Math.min(sh - ch, Math.round(actualShotLayout === "padded" ? 0 : interpCrop.y)));
  const activeShot = preview?.shots?.find((s) => s.shot_id === (currentObs?.shot_id ?? 0));
  const activeFallbackReason = activeShot?.fallback_reason || preview?.fallback_reason;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-cf-panel border border-cf-border rounded-xl w-full max-w-4xl max-h-[92vh] overflow-y-auto shadow-2xl p-6 space-y-5">
        {(() => {
          const clipRules = (characterFocus?.timeline_rules || []).filter(
            (r) => Math.min(clipEnd, r.end) - Math.max(clipStart, r.start) > 0.05
          );
          if (clipRules.length === 0) return null;
          const nameMap = Object.fromEntries(
            (characterFocus?.characters || []).map((c) => [c.id, c.name])
          );
          const fmt = (sec: number) => {
            const s = Math.max(0, Math.floor(sec));
            return `${Math.floor(s / 60)}:${(s % 60).toString().padStart(2, "0")}`;
          };
          return (
            <div className="flex flex-wrap items-center gap-2 rounded-lg bg-cf-moss/55 border border-cf-accent/35 px-3 py-2 text-[11px]">
              <span className="font-semibold text-cf-accent">Timeline Character Rules:</span>
              {clipRules.map((r) => (
                <span key={r.id} className="font-mono px-1.5 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text">
                  {fmt(r.start)}–{fmt(r.end)} →{" "}
                  {r.mode === "focus_character"
                    ? nameMap[r.character_id || ""] || r.character_id || "Person"
                    : r.mode}
                </span>
              ))}
            </div>
          );
        })()}
        <div className="flex items-center justify-between border-b border-cf-border pb-3.5">
          <div>
            <h3 className="text-lg font-bold tracking-tight text-cf-text flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-cf-accent" />
              Live Crop Path &amp; Active Speaker Preview
            </h3>
            <p className="text-xs text-cf-muted mt-0.5">
              Click any detected person box to lock onto them, scrub timestamps, or adjust crop offset manually before rendering.
            </p>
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

        {loading ? (
          <div className="py-16 text-center space-y-3">
            <Loader2 className="w-7 h-7 animate-spin text-cf-accent mx-auto" />
            <p className="text-xs font-mono text-cf-muted">
              Sampling frames, detecting faces &amp; mouth speech activity...
            </p>
          </div>
        ) : preview ? (
          <>
            {/* Status & Fallback Reason Banner */}
            <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl bg-cf-deep border border-cf-border text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="cf-badge-mono bg-cf-raised border-cf-border text-cf-accent uppercase">
                  Mode: {preview.tracking_mode}
                </span>
                <span
                  className={`cf-badge-mono uppercase ${
                    actualShotLayout === "padded"
                      ? "bg-cf-warn/15 text-cf-warn border-cf-warn/35"
                      : "bg-cf-moss text-cf-accent border-cf-accent/35"
                  }`}
                >
                  Shot #{currentObs?.shot_id ?? 0} ·{" "}
                  {actualShotLayout === "padded" ? "Padded Fit" : "Contained Crop"}
                </span>
                <span className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted">
                  Target: {preview.target_width}×{preview.target_height} ({preview.aspect_ratio})
                </span>
                {preview.is_two_person && (
                  <span className="cf-badge-mono bg-cf-raised border-cf-accent/30 text-cf-text font-semibold">
                    <Users className="w-3 h-3 text-cf-accent" /> Group / 2+ Speakers
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowDebugOverlay((v) => !v)}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] font-mono font-medium transition-colors ${
                    showDebugOverlay
                      ? "bg-cf-moss border-cf-accent/45 text-cf-accent"
                      : "border-cf-border bg-cf-panel text-cf-muted hover:text-cf-text"
                  }`}
                >
                  <Eye className="w-3 h-3" />
                  Debug Overlay: {showDebugOverlay ? "ON" : "OFF"}
                </button>
                <a
                  href={api.getCropDebugVideoUrl(projectId, clipId, platform)}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-cf-border bg-cf-panel text-[11px] font-mono font-medium text-cf-muted hover:border-cf-accent/45 hover:text-cf-accent transition-colors"
                >
                  <Download className="w-3 h-3" />
                  Debug MP4
                </a>
              </div>
              {activeFallbackReason && (
                <div className="w-full flex items-center gap-1.5 text-cf-warn pt-1 text-xs">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                  <span>{activeFallbackReason}</span>
                </div>
              )}
            </div>

            {/* Interactive Video + Exact-Ratio Bounding Overlay */}
            <div className="bg-black rounded-lg overflow-hidden border border-cf-border flex items-center justify-center max-h-[380px]">
              <div
                style={{ aspectRatio: `${sw} / ${sh}` }}
                className="relative h-full max-h-[380px] max-w-full w-auto"
              >
                <TunnelVideo
                  ref={videoRef}
                  src={api.getProxyUrl(projectId)}
                  muted
                  playsInline
                  preload="metadata"
                  onLoadedMetadata={() => {
                    if (videoRef.current) videoRef.current.currentTime = clipStart;
                  }}
                  className="w-full h-full object-fill block"
                />

                {/* Overlay canvas layer locked 1:1 to exact decoded frame dimensions */}
                <div className="absolute inset-0 pointer-events-none">
                  {/* Darkened outside crop area highlight + Active crop window */}
                  {framingMode !== "blurred_fit" &&
                    framingMode !== "interview_split" &&
                    actualShotLayout !== "padded" && (
                      <div
                        style={{
                          left: `${(clampedX / sw) * 100}%`,
                          top: `${(rawY / sh) * 100}%`,
                          width: `${(cw / sw) * 100}%`,
                          height: `${(ch / sh) * 100}%`,
                        }}
                        className="absolute border-2 border-cf-accent bg-cf-accent/10 shadow-[0_0_0_9999px_rgba(0,0,0,0.5)]"
                      >
                        <span className="absolute top-1.5 left-1.5 bg-cf-accent text-cf-accent-ink text-[10px] font-bold px-1.5 py-0.5 rounded shadow font-mono">
                          {lockX !== null
                            ? `LOCKED (${clampedX},${rawY})`
                            : `CROP ${cw}×${ch} @ (${clampedX},${rawY})`}
                        </span>
                      </div>
                    )}

                {actualShotLayout === "padded" && framingMode !== "interview_split" && (
                  <div className="absolute inset-1 border-2 border-dashed border-amber-400/90 rounded pointer-events-none">
                    <span className="absolute top-2 left-2 bg-amber-400 text-cf-accent-ink text-[10px] font-bold px-2 py-0.5 rounded shadow font-mono">
                      FULL-FRAME PADDED FALLBACK (Shot #{currentObs?.shot_id ?? 0})
                    </span>
                  </div>
                )}

                {/* Debug Overlay: Protected Head Union */}
                {showDebugOverlay && currentObs?.protected_union && (
                  <div
                    style={{
                      left: `${(currentObs.protected_union[0] / sw) * 100}%`,
                      top: `${(currentObs.protected_union[1] / sh) * 100}%`,
                      width: `${
                        ((currentObs.protected_union[2] - currentObs.protected_union[0]) /
                          sw) *
                        100
                      }%`,
                      height: `${
                        ((currentObs.protected_union[3] - currentObs.protected_union[1]) /
                          sh) *
                        100
                      }%`,
                    }}
                    className="absolute border border-amber-400/90 border-dotted pointer-events-none"
                  />
                )}

                {/* Detected Face / Person Boxes & Protected Head Boxes */}
                {currentObs?.boxes.map((box, bIdx) => {
                  const isActive = currentObs.active_index === bIdx;
                  const hb = box.head_box;
                  return (
                    <React.Fragment key={bIdx}>
                      {showDebugOverlay && hb && (
                        <div
                          style={{
                            left: `${(hb.x / sw) * 100}%`,
                            top: `${(hb.y / sh) * 100}%`,
                            width: `${(hb.width / sw) * 100}%`,
                            height: `${(hb.height / sh) * 100}%`,
                          }}
                          className="absolute border-2 border-dashed border-cyan-400/85 bg-cyan-400/5 rounded pointer-events-none"
                        />
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          setTargetFaceIndex(bIdx);
                          setLockX(null);
                          toast.info(`Targeting Track #${box.track_id ?? bIdx + 1}`);
                        }}
                        style={{
                          left: `${(box.x / sw) * 100}%`,
                          top: `${(box.y / sh) * 100}%`,
                          width: `${(box.width / sw) * 100}%`,
                          height: `${(box.height / sh) * 100}%`,
                        }}
                        className={`pointer-events-auto absolute border-2 rounded transition-colors cursor-pointer ${
                          box.is_speaking
                            ? "border-emerald-400 bg-emerald-400/15"
                            : isActive
                            ? "border-amber-400 bg-amber-400/10"
                            : "border-white/70 hover:border-cf-accent"
                        }`}
                        title={`Track #${box.track_id ?? bIdx + 1} (${
                          box.source || box.kind
                        }) — mouth ${(box.mouth_activity * 100).toFixed(0)}%`}
                      >
                        <span
                          className={`absolute -top-5 left-0 text-[10px] font-mono font-bold px-1.5 py-0.5 rounded whitespace-nowrap ${
                            box.is_speaking
                              ? "bg-emerald-500 text-white"
                              : isActive
                              ? "bg-amber-400 text-cf-accent-ink"
                              : "bg-cf-bg/90 text-cf-text border border-cf-border"
                          }`}
                        >
                          {box.character_name
                            ? box.character_name
                            : box.track_id
                            ? `T${box.track_id}`
                            : `#${bIdx + 1}`}{" "}
                          {box.is_speaking
                            ? "🗣️ Speaking"
                            : isActive
                            ? "Focused"
                            : box.kind}
                          {box.interpolated ? " · interp" : ""}
                          {box.partially_clipped ? " · clipped" : ""}
                        </span>
                      </button>
                    </React.Fragment>
                  );
                })}
                </div>
              </div>
            </div>

            {/* Frame Scrubber & Real-Time Playback */}
            {obsList.length > 0 && (
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-cf-muted">
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="secondary" onClick={togglePlay}>
                      {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                      {isPlaying ? "Pause" : "Play Live"}
                    </Button>
                    <span className="font-mono tabular-nums">
                      {(clipStart + activeTimeRel).toFixed(2)}s
                    </span>
                  </div>
                  <span className="font-mono tabular-nums text-cf-accent">
                    Sample {sampleIdx + 1}/{obsList.length} · Speech Energy:{" "}
                    {Math.round((currentObs?.speech_energy || 0) * 100)}%
                    {preview?.character_focus_used && preview.character_focus_used.length > 0
                      ? ` · Focus: ${preview.character_focus_used.join(", ")}`
                      : ""}
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={Math.max(0, obsList.length - 1)}
                  value={sampleIdx}
                  onChange={(e) => handleScrubSample(Number(e.target.value))}
                  className="w-full accent-[#C1FB79] cursor-pointer"
                />
                {showDebugOverlay && currentObs && (
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 p-2.5 rounded-lg bg-cf-deep border border-cf-border text-[11px] font-mono tabular-nums text-cf-muted">
                    <div>
                      Scene/Shot: S{currentObs.scene_id ?? 0} / #{currentObs.shot_id ?? 0} (
                      {actualShotLayout})
                    </div>
                    <div>
                      Feasible X:{" "}
                      {currentObs.feasible_x_range
                        ? `[${currentObs.feasible_x_range[0]}..${currentObs.feasible_x_range[1]}]`
                        : "infeasible / n/a"}
                    </div>
                    <div>
                      Head Union:{" "}
                      {currentObs.protected_union
                        ? `[${currentObs.protected_union.join(",")}]`
                        : "none"}
                    </div>
                    <div>
                      {activeShot
                        ? `Speed: ${activeShot.max_speed_px_s ?? 0} px/s${
                            activeShot.is_stationary ? " (still)" : ""
                          }`
                        : ""}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Framing Mode + Manual Fine Controls */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-3 border-t border-cf-border">
              <div className="space-y-2">
                <label className="cf-label mb-1">Framing Composition</label>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
                  {FRAMING_MODES.map((m) => (
                    <button
                      key={m.value}
                      type="button"
                      onClick={() => {
                        setFramingMode(m.value);
                        if (m.value !== "interview_split") {
                          loadPreview(m.value);
                        }
                      }}
                      className={`p-2 rounded-lg border text-left transition-colors ${
                        framingMode === m.value
                          ? "border-cf-accent/55 bg-cf-moss text-cf-text"
                          : "border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text hover:bg-cf-raised/40"
                      }`}
                    >
                      <div
                        className={`text-xs font-semibold ${
                          framingMode === m.value ? "text-cf-accent" : ""
                        }`}
                      >
                        {m.label}
                      </div>
                      <div className="text-[10px] text-cf-dim leading-tight mt-0.5">
                        {m.desc}
                      </div>
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-3.5">
                <div>
                  <div className="flex items-center justify-between text-xs text-cf-text mb-1.5">
                    <span className="font-semibold flex items-center gap-1.5">
                      <Lock className="w-3.5 h-3.5 text-cf-accent" />
                      Manual Lock X Position (
                      <span className="font-mono tabular-nums text-cf-accent">
                        {lockX !== null ? `${lockX}px` : "Dynamic Auto"}
                      </span>
                      )
                    </span>
                    {lockX !== null && (
                      <button
                        type="button"
                        onClick={() => setLockX(null)}
                        className="text-[11px] font-medium text-cf-accent hover:underline"
                      >
                        Unlock
                      </button>
                    )}
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={Math.max(1, sw - cw)}
                    value={lockX !== null ? lockX : clampedX}
                    onChange={(e) => setLockX(Number(e.target.value))}
                    className="w-full accent-[#C1FB79] cursor-pointer"
                  />
                </div>

                <div>
                  <div className="flex items-center justify-between text-xs text-cf-text mb-1.5">
                    <span className="font-semibold flex items-center gap-1.5">
                      <User className="w-3.5 h-3.5 text-cf-accent" />
                      Tracking Horizontal Bias (
                      <span className="font-mono tabular-nums text-cf-accent">
                        {biasX > 0 ? `+${biasX}` : biasX}px
                      </span>
                      )
                    </span>
                    <span className="text-[11px] text-cf-dim">
                      Nudge camera left/right
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-250}
                    max={250}
                    step={10}
                    value={biasX}
                    onChange={(e) => {
                      setBiasX(Number(e.target.value));
                      setLockX(null);
                    }}
                    className="w-full accent-[#C1FB79] cursor-pointer"
                  />
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2.5 pt-3 border-t border-cf-border">
              <Button variant="ghost" size="sm" onClick={handleReset}>
                <RotateCcw className="w-3.5 h-3.5" />
                Reset Auto
              </Button>
              <Button variant="secondary" size="sm" onClick={onClose}>
                Close
              </Button>
              <Button size="sm" onClick={handleSave} disabled={saving}>
                {saving ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Save className="w-3.5 h-3.5" />
                )}
                Save Framing Override
              </Button>
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
};
