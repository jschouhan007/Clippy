"use client";

import React, { useEffect, useState } from "react";
import { Pause, Play, RotateCcw, Sparkles, Repeat } from "lucide-react";
import { TunnelImage } from "@/components/ui/TunnelImage";
import type {
  PickerEffectMode,
  PickerFitMode,
  Studio3TransitionEffect,
} from "@/types";

export interface FxTransitionLivePreviewProps {
  /** Active panel image URL (Panel B — target panel for both effect & transition). */
  currentImageUrl?: string | null;
  /** Previous selected panel image URL (Panel A — outgoing panel for transition). */
  prevImageUrl?: string | null;
  /** Currently selected motion/panel effect. */
  effect: PickerEffectMode | string;
  /** Currently selected incoming transition. */
  transition: Studio3TransitionEffect | string;
  /** Currently selected fit mode (applied accurately in the preview). */
  fitMode?: PickerFitMode;
  /** Label for current panel (e.g. "Panel 3"). */
  currentLabel?: string;
  /** Label for previous panel (e.g. "Panel 2"). */
  prevLabel?: string;
  /** Optional compact styling for drawers. */
  compact?: boolean;
  /** Optional callback to preview-select effect/transition from quick chips? Keep read-only by default. */
  mode?: "both" | "effect" | "transition";
}

const EFFECT_META: Record<string, { label: string; desc: string }> = {
  none: { label: "None", desc: "Static frame with no extra motion." },
  zoom_in: { label: "Zoom In", desc: "Slowly scales 1.00× → 1.12× across clip." },
  zoom_out: { label: "Zoom Out", desc: "Pulls back 1.12× → 1.00× to reveal scene." },
  pop: { label: "Pop In", desc: "Fast 0.22s punch zoom (1.00× → 1.10×) on entry." },
  fade: { label: "Fade In", desc: "Smooth opacity fade-in over 0.22s." },
  shake: { label: "Impact Shake", desc: "High-energy camera rattle (±6px / ±7px)." },
};

const TX_META: Record<string, { label: string; desc: string }> = {
  cut: { label: "Hard Cut", desc: "Instant snap from Panel A to Panel B." },
  fade: { label: "Crossfade", desc: "Smooth opacity blend between panels." },
  fade_fast: { label: "Fast Fade", desc: "Snappy quick crossfade." },
  cross_dissolve: { label: "Smooth Dissolve", desc: "Soft lingering dissolve blend." },
  blur_dissolve: { label: "Blur Dissolve", desc: "Blurs out A while sharpening B." },
  dip_black: { label: "Dip to Black", desc: "Fades through pure black frame." },
  flash: { label: "White Flash", desc: "Bright anime impact flash peak." },
  whip_pan: { label: "Whip Pan", desc: "Fast horizontal camera whip + blur." },
  zoom_in: { label: "Zoom In Cut", desc: "Punches forward into Panel B." },
  zoom_out: { label: "Zoom Out Reveal", desc: "Pulls back from Panel A to reveal B." },
  zoom_punch: { label: "Zoom Punch", desc: "Aggressive scale snap + impact recoil." },
  zoom_through: { label: "Zoom Through", desc: "Flies straight through A into B." },
  slide: { label: "Slide Left", desc: "Panel B slides in from right to left." },
  slide_right: { label: "Slide Right", desc: "Panel B slides in from left to right." },
  slide_up: { label: "Slide Up", desc: "Panel B rises smoothly from bottom." },
  slide_down: { label: "Slide Down", desc: "Panel B drops smoothly from top." },
  push_left: { label: "Push Left", desc: "Panel B pushes Panel A off to the left." },
  slash_wipe: { label: "Vertical Slash", desc: "Vertical blade wipe with bright seam." },
  sword_slash: { label: "Sword Slash", desc: "Diagonal katana slice + flash streak." },
  diag_wipe: { label: "Diagonal Wipe", desc: "Clean angled corner-to-corner reveal." },
  circle_wipe: { label: "Circle Iris Open", desc: "Expands circle outward from center." },
  circle_close: { label: "Circle Iris Close", desc: "Closes iris then reveals Panel B." },
  spin: { label: "Radial Spin", desc: "Fast rotational spin swap with blur." },
  glitch: { label: "Glitch", desc: "Digital slice jitter + neon flash." },
  rgb_split: { label: "RGB Split", desc: "Red/cyan chromatic split snap." },
  split_open: { label: "Split Screen Open", desc: "Parts Panel A from center outward." },
  curtain: { label: "Stage Curtain", desc: "Sweeps twin curtains apart cleanly." },
  blinds: { label: "Venetian Blinds", desc: "Alternating horizontal louver reveal." },
  pixel_dissolve: { label: "Pixel Dissolve", desc: "Coarse pixelate melt into Panel B." },
  shatter_tx: { label: "Diamond Shatter", desc: "Expanding diamond burst reveal." },
  ink_wipe: { label: "Ink Splatter Wipe", desc: "Organic dark ink sweep into Panel B." },
  page_turn: { label: "Comic Page Turn", desc: "3D perspective manhwa page flip." },
  film_burn: { label: "Film Burn", desc: "Warm amber-orange film burn flash." },
  light_leak: { label: "Light Leak Wipe", desc: "Golden diagonal flare sweep." },
  shake_cut: { label: "Shake Cut", desc: "Hard cut straight into impact shake." },
  squeeze_h: { label: "Horizontal Squeeze", desc: "Squashes A horizontally, expands B." },
  wind_left: { label: "Wind Gust Sweep", desc: "Motion-streaked gust sweeps B across." },
};

function PanelArtwork({
  url,
  alt,
  variant,
  fitMode = "contain_blur",
  panActive = false,
  durationSec = 2.4,
}: {
  url?: string | null;
  alt: string;
  variant: "A" | "B";
  fitMode?: PickerFitMode;
  panActive?: boolean;
  durationSec?: number;
}) {
  if (!url) {
    return variant === "A" ? (
      <div className="w-full h-full flex flex-col items-center justify-center bg-gradient-to-br from-[#1d283a] via-[#131a26] to-[#0b0f17] text-white/90 select-none relative overflow-hidden">
        <div
          className="absolute inset-0 opacity-20"
          style={{
            backgroundImage:
              "radial-gradient(circle at 28% 22%, #60a5fa 0%, transparent 45%), repeating-linear-gradient(-45deg, transparent 0 12px, rgba(255,255,255,0.06) 12px 14px)",
          }}
        />
        <span className="text-[22px] font-black tracking-tight text-sky-300/95 drop-shadow">A</span>
        <span className="text-[8px] font-mono uppercase tracking-widest text-white/60 mt-0.5">Prev Panel</span>
      </div>
    ) : (
      <div className="w-full h-full flex flex-col items-center justify-center bg-gradient-to-br from-[#2a1f3d] via-[#1a1626] to-[#0c1015] text-white/90 select-none relative overflow-hidden">
        <div
          className="absolute inset-0 opacity-25"
          style={{
            backgroundImage:
              "radial-gradient(circle at 72% 28%, #c1fb79 0%, transparent 48%), repeating-linear-gradient(45deg, transparent 0 12px, rgba(193,251,121,0.09) 12px 14px)",
          }}
        />
        <span className="text-[22px] font-black tracking-tight text-[#c1fb79] drop-shadow">B</span>
        <span className="text-[8px] font-mono uppercase tracking-widest text-white/60 mt-0.5">Active Panel</span>
      </div>
    );
  }

  if (fitMode === "cover") {
    return (
      <TunnelImage
        src={url}
        alt={alt}
        eager
        fillContainer
        className="w-full h-full object-cover"
      />
    );
  }

  if (fitMode === "pan_down") {
    return (
      <div className="w-full h-full overflow-hidden relative bg-[#0a0c10]">
        <div
          className={panActive ? "w-full absolute left-0 top-0" : "w-full h-full relative"}
          style={
            panActive
              ? {
                  height: "145%",
                  animation: `fxp-pan-down ${durationSec}s ease-in-out infinite`,
                }
              : undefined
          }
        >
          <TunnelImage
            src={url}
            alt={alt}
            eager
            fillContainer
            className="w-full h-full object-cover object-top"
          />
        </div>
      </div>
    );
  }

  return (
    <div className="w-full h-full relative overflow-hidden bg-[#0a0c10]">
      {fitMode === "contain_blur" && (
        <div
          className="absolute inset-0 blur-md opacity-45 pointer-events-none"
          style={{ transform: "scale(1.18)" }}
        >
          <TunnelImage
            src={url}
            alt=""
            eager
            fillContainer
            className="w-full h-full object-cover"
          />
        </div>
      )}
      <TunnelImage
        src={url}
        alt={alt}
        eager
        fillContainer
        className="relative z-10 w-full h-full object-contain"
      />
    </div>
  );
}

/**
 * Zero-latency live in-browser preview showing how the selected Motion Effect and
 * Incoming Transition will look on the real selected panel(s) before rendering.
 */
export const FxTransitionLivePreview: React.FC<FxTransitionLivePreviewProps> = ({
  currentImageUrl,
  prevImageUrl,
  effect,
  transition,
  fitMode = "contain_blur",
  currentLabel = "Panel B",
  prevLabel = "Panel A",
  compact = false,
  mode = "both",
}) => {
  const [playing, setPlaying] = useState(true);
  const [slowMo, setSlowMo] = useState(false);
  const [replaySeed, setReplaySeed] = useState(0);

  // Automatically replay cleanly whenever user picks a different effect/transition/fit/panel
  useEffect(() => {
    setReplaySeed((n) => n + 1);
  }, [effect, transition, fitMode, currentImageUrl, prevImageUrl]);

  const effId = effect || "none";
  const txId = transition || "cut";
  const effMeta = EFFECT_META[effId] || { label: effId, desc: "Live motion preview." };
  const txMeta = TX_META[txId] || { label: txId, desc: "Live transition preview." };

  const fxDur = slowMo ? 3.8 : 2.0;
  const txDur = slowMo ? 3.6 : 2.0;
  const playState: React.CSSProperties["animationPlayState"] = playing ? "running" : "paused";

  const frameClass = compact ? "w-[82px]" : "w-[104px] sm:w-[116px]";

  return (
    <div className="rounded-xl bg-cf-deep/90 border border-cf-border p-2.5 space-y-2">
      {/* Header + Playback Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[10px] font-mono uppercase tracking-wider text-cf-accent">
          <Sparkles className="w-3 h-3" />
          <span>Live FX &amp; Transition Preview</span>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setSlowMo((v) => !v)}
            className={`px-1.5 py-0.5 rounded text-[10px] font-mono border cursor-pointer transition-colors ${
              slowMo
                ? "bg-cf-accent/20 border-cf-accent/60 text-cf-accent"
                : "bg-cf-surface border-cf-border text-cf-muted hover:text-cf-text"
            }`}
            title="Toggle 0.5× slow motion to inspect fast effects"
          >
            {slowMo ? "0.5×" : "1×"}
          </button>
          <button
            type="button"
            onClick={() => setPlaying((v) => !v)}
            className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-cf-surface border border-cf-border text-cf-muted hover:text-cf-text cursor-pointer"
            title={playing ? "Pause preview" : "Resume preview"}
          >
            {playing ? <Pause className="w-2.5 h-2.5" /> : <Play className="w-2.5 h-2.5" />}
            {playing ? "Pause" : "Play"}
          </button>
          <button
            type="button"
            onClick={() => {
              setPlaying(true);
              setReplaySeed((n) => n + 1);
            }}
            className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-[10px] font-mono bg-cf-surface border border-cf-border text-cf-muted hover:text-cf-accent cursor-pointer"
            title="Replay animation from start"
          >
            <RotateCcw className="w-2.5 h-2.5" />
            Replay
          </button>
        </div>
      </div>

      {/* Live Preview Stage(s) */}
      <div className={`grid gap-2.5 ${mode === "both" ? "grid-cols-2" : "grid-cols-1"}`}>
        {(mode === "both" || mode === "effect") && (
          <div className="flex items-start gap-2.5 rounded-lg bg-cf-surface/70 border border-cf-border/80 p-2">
            <div
              key={`fx-${effId}-${fitMode}-${replaySeed}`}
              className={`relative shrink-0 aspect-[9/16] rounded-lg overflow-hidden border border-white/15 bg-black shadow-inner ${frameClass}`}
            >
              <div
                className="w-full h-full will-change-transform"
                style={{
                  animationName: `fxp-eff-${effId}`,
                  animationDuration: `${fxDur}s`,
                  animationTimingFunction: effId === "pop" ? "cubic-bezier(0.22, 1, 0.36, 1)" : "linear",
                  animationIterationCount: "infinite",
                  animationPlayState: playState,
                }}
              >
                <PanelArtwork
                  url={currentImageUrl}
                  alt={currentLabel}
                  variant="B"
                  fitMode={fitMode}
                  panActive={fitMode === "pan_down" && playing}
                  durationSec={fxDur}
                />
              </div>
              <span className="pointer-events-none absolute top-1 left-1 px-1 py-0.5 rounded bg-black/70 text-[8px] font-mono text-[#c1fb79]">
                FX
              </span>
              {fitMode === "pan_down" && (
                <span className="pointer-events-none absolute bottom-1 right-1 px-1 py-0.5 rounded bg-black/70 text-[7px] font-mono text-sky-300">
                  PAN ↓
                </span>
              )}
            </div>
            <div className="min-w-0 flex-1 space-y-1 pt-0.5">
              <div className="text-[9px] font-mono uppercase tracking-wider text-cf-dim">
                Panel Effect
              </div>
              <div className="text-xs font-semibold text-cf-text truncate">{effMeta.label}</div>
              <p className="text-[10px] leading-snug text-cf-muted">{effMeta.desc}</p>
              <div className="text-[9px] font-mono text-cf-dim pt-0.5 truncate">
                Fit: {fitMode} · {currentLabel}
              </div>
            </div>
          </div>
        )}

        {(mode === "both" || mode === "transition") && (
          <div className="flex items-start gap-2.5 rounded-lg bg-cf-surface/70 border border-cf-border/80 p-2">
            <div
              key={`tx-${txId}-${replaySeed}`}
              className={`relative shrink-0 aspect-[9/16] rounded-lg overflow-hidden border border-white/15 bg-black shadow-inner ${frameClass}`}
              style={{ perspective: "420px" }}
            >
              {/* Outgoing Panel A */}
              <div
                className="absolute inset-0 will-change-transform"
                style={{
                  animationName: `fxp-txa-${txId}`,
                  animationDuration: `${txDur}s`,
                  animationTimingFunction: "ease-in-out",
                  animationIterationCount: "infinite",
                  animationPlayState: playState,
                }}
              >
                <PanelArtwork
                  url={prevImageUrl}
                  alt={prevLabel}
                  variant="A"
                  fitMode="cover"
                />
              </div>

              {/* Incoming Panel B */}
              <div
                className="absolute inset-0 will-change-transform"
                style={{
                  animationName: `fxp-txb-${txId}`,
                  animationDuration: `${txDur}s`,
                  animationTimingFunction: "ease-in-out",
                  animationIterationCount: "infinite",
                  animationPlayState: playState,
                }}
              >
                <PanelArtwork
                  url={currentImageUrl}
                  alt={currentLabel}
                  variant="B"
                  fitMode="cover"
                />
              </div>

              {/* Accent VFX overlays for flash / dip_black / film_burn / light_leak / slash / glitch / rgb_split */}
              {txId === "flash" && (
                <div
                  className="pointer-events-none absolute inset-0 bg-white opacity-0"
                  style={{
                    animation: `fxp-ov-flash ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "dip_black" && (
                <div
                  className="pointer-events-none absolute inset-0 bg-black opacity-0"
                  style={{
                    animation: `fxp-ov-dip-black ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "film_burn" && (
                <div
                  className="pointer-events-none absolute inset-0 opacity-0 mix-blend-screen"
                  style={{
                    background:
                      "radial-gradient(circle at 30% 45%, #fff3b0 0%, #ff7b00 38%, #c1121f 75%, transparent 100%)",
                    animation: `fxp-ov-flash ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "light_leak" && (
                <div
                  className="pointer-events-none absolute inset-0 opacity-0 mix-blend-screen"
                  style={{
                    background:
                      "linear-gradient(125deg, transparent 10%, rgba(255,210,120,0.92) 45%, rgba(255,120,60,0.65) 62%, transparent 90%)",
                    animation: `fxp-ov-sweep ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "sword_slash" && (
                <div
                  className="pointer-events-none absolute -inset-x-6 top-1/2 h-2 bg-white shadow-[0_0_14px_4px_#c1fb79] opacity-0"
                  style={{
                    transform: "rotate(-32deg) translateY(-50%)",
                    animation: `fxp-ov-slash ${txDur}s ease-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "slash_wipe" && (
                <div
                  className="pointer-events-none absolute inset-y-0 w-1.5 bg-white shadow-[0_0_12px_3px_#38bdf8] opacity-0"
                  style={{
                    animation: `fxp-ov-vslash ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {(txId === "glitch" || txId === "rgb_split") && (
                <div
                  className="pointer-events-none absolute inset-0 opacity-0 mix-blend-screen"
                  style={{
                    background:
                      "linear-gradient(90deg, rgba(255,0,80,0.65) 0 33%, transparent 33% 66%, rgba(0,240,255,0.65) 66% 100%)",
                    animation: `fxp-ov-glitch ${txDur}s steps(4, end) infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}
              {txId === "ink_wipe" && (
                <div
                  className="pointer-events-none absolute inset-0 opacity-0"
                  style={{
                    background:
                      "radial-gradient(circle at 50% 50%, rgba(10,10,14,0.92) 0 40%, rgba(10,10,14,0.35) 65%, transparent 100%)",
                    animation: `fxp-ov-flash ${txDur}s ease-in-out infinite`,
                    animationPlayState: playState,
                  }}
                />
              )}

              <span className="pointer-events-none absolute top-1 left-1 px-1 py-0.5 rounded bg-black/70 text-[8px] font-mono text-sky-300 inline-flex items-center gap-0.5">
                <Repeat className="w-2 h-2" />
                A→B
              </span>
            </div>

            <div className="min-w-0 flex-1 space-y-1 pt-0.5">
              <div className="text-[9px] font-mono uppercase tracking-wider text-cf-dim">
                Transition In
              </div>
              <div className="text-xs font-semibold text-cf-text truncate">{txMeta.label}</div>
              <p className="text-[10px] leading-snug text-cf-muted">{txMeta.desc}</p>
              <div className="text-[9px] font-mono text-cf-dim pt-0.5 truncate">
                {prevImageUrl ? `${prevLabel} → ${currentLabel}` : `A → ${currentLabel}`}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Scoped keyframes for all Studio 3 motion effects & 37 transitions */}
      <style>{`
        /* ===== Motion Effects ===== */
        @keyframes fxp-eff-none { 0%,100% { transform: none; } }
        @keyframes fxp-eff-zoom_in { 0% { transform: scale(1); } 82%,100% { transform: scale(1.12); } }
        @keyframes fxp-eff-zoom_out { 0% { transform: scale(1.12); } 82%,100% { transform: scale(1); } }
        @keyframes fxp-eff-pop {
          0% { transform: scale(0.92); }
          14% { transform: scale(1.10); }
          26%,100% { transform: scale(1.06); }
        }
        @keyframes fxp-eff-fade {
          0% { opacity: 0; }
          18%,100% { opacity: 1; }
        }
        @keyframes fxp-eff-shake {
          0%,100% { transform: translate(0, 0) scale(1.12); }
          10% { transform: translate(-5px, 4px) scale(1.12); }
          20% { transform: translate(6px, -6px) scale(1.12); }
          30% { transform: translate(-6px, -3px) scale(1.12); }
          40% { transform: translate(5px, 6px) scale(1.12); }
          50% { transform: translate(-4px, 5px) scale(1.12); }
          60% { transform: translate(4px, -4px) scale(1.12); }
          70% { transform: translate(-3px, 2px) scale(1.12); }
          80% { transform: translate(2px, -2px) scale(1.12); }
        }
        @keyframes fxp-pan-down {
          0%,10% { transform: translateY(0%); }
          80%,100% { transform: translateY(-31%); }
        }

        /* ===== Accent Overlays ===== */
        @keyframes fxp-ov-flash { 0%,28% { opacity: 0; } 46% { opacity: 0.95; } 68%,100% { opacity: 0; } }
        @keyframes fxp-ov-dip-black { 0%,24% { opacity: 0; } 48% { opacity: 1; } 74%,100% { opacity: 0; } }
        @keyframes fxp-ov-sweep {
          0%,25% { opacity: 0; transform: translateX(-110%); }
          48% { opacity: 0.95; transform: translateX(0%); }
          72%,100% { opacity: 0; transform: translateX(110%); }
        }
        @keyframes fxp-ov-slash {
          0%,30% { opacity: 0; transform: rotate(-32deg) translate(-120%, -50%); }
          46% { opacity: 1; transform: rotate(-32deg) translate(0%, -50%); }
          62%,100% { opacity: 0; transform: rotate(-32deg) translate(120%, -50%); }
        }
        @keyframes fxp-ov-vslash {
          0%,28% { opacity: 0; left: 0%; }
          32% { opacity: 1; left: 0%; }
          64% { opacity: 1; left: 100%; }
          68%,100% { opacity: 0; left: 100%; }
        }
        @keyframes fxp-ov-glitch {
          0%,32%,68%,100% { opacity: 0; transform: translateX(0); }
          38% { opacity: 0.9; transform: translateX(-6px); }
          48% { opacity: 0.85; transform: translateX(7px); }
          58% { opacity: 0.7; transform: translateX(-4px); }
        }

        /* ===== Default Fallback (cut) ===== */
        @keyframes fxp-txa-cut { 0%,46% { opacity: 1; } 47%,100% { opacity: 0; } }
        @keyframes fxp-txb-cut { 0%,46% { opacity: 0; } 47%,100% { opacity: 1; } }

        /* ===== Fades & Dissolves ===== */
        @keyframes fxp-txa-fade { 0%,28% { opacity: 1; } 64%,100% { opacity: 0; } }
        @keyframes fxp-txb-fade { 0%,28% { opacity: 0; } 64%,100% { opacity: 1; } }

        @keyframes fxp-txa-fade_fast { 0%,38% { opacity: 1; } 56%,100% { opacity: 0; } }
        @keyframes fxp-txb-fade_fast { 0%,38% { opacity: 0; } 56%,100% { opacity: 1; } }

        @keyframes fxp-txa-cross_dissolve { 0%,20% { opacity: 1; } 72%,100% { opacity: 0; } }
        @keyframes fxp-txb-cross_dissolve { 0%,20% { opacity: 0; } 72%,100% { opacity: 1; } }

        @keyframes fxp-txa-blur_dissolve {
          0%,25% { opacity: 1; filter: blur(0px); }
          64%,100% { opacity: 0; filter: blur(10px); }
        }
        @keyframes fxp-txb-blur_dissolve {
          0%,25% { opacity: 0; filter: blur(10px); }
          64%,100% { opacity: 1; filter: blur(0px); }
        }

        @keyframes fxp-txa-dip_black { 0%,47% { opacity: 1; } 48%,100% { opacity: 0; } }
        @keyframes fxp-txb-dip_black { 0%,47% { opacity: 0; } 48%,100% { opacity: 1; } }

        @keyframes fxp-txa-flash { 0%,46% { opacity: 1; } 47%,100% { opacity: 0; } }
        @keyframes fxp-txb-flash { 0%,46% { opacity: 0; } 47%,100% { opacity: 1; } }

        @keyframes fxp-txa-film_burn { 0%,46% { opacity: 1; } 47%,100% { opacity: 0; } }
        @keyframes fxp-txb-film_burn { 0%,46% { opacity: 0; } 47%,100% { opacity: 1; } }

        @keyframes fxp-txa-light_leak { 0%,30% { opacity: 1; } 64%,100% { opacity: 0; } }
        @keyframes fxp-txb-light_leak { 0%,30% { opacity: 0; } 64%,100% { opacity: 1; } }

        /* ===== Whip Pan & Zooms ===== */
        @keyframes fxp-txa-whip_pan {
          0%,30% { transform: translateX(0); filter: blur(0); }
          52%,100% { transform: translateX(-100%); filter: blur(5px); }
        }
        @keyframes fxp-txb-whip_pan {
          0%,30% { transform: translateX(100%); filter: blur(5px); }
          52%,100% { transform: translateX(0); filter: blur(0); }
        }

        @keyframes fxp-txa-zoom_in {
          0%,28% { transform: scale(1); opacity: 1; }
          60%,100% { transform: scale(1.45); opacity: 0; }
        }
        @keyframes fxp-txb-zoom_in {
          0%,28% { transform: scale(0.75); opacity: 0; }
          60%,100% { transform: scale(1); opacity: 1; }
        }

        @keyframes fxp-txa-zoom_out {
          0%,28% { transform: scale(1); opacity: 1; }
          62%,100% { transform: scale(0.65); opacity: 0; }
        }
        @keyframes fxp-txb-zoom_out {
          0%,28% { transform: scale(1.4); opacity: 0; }
          62%,100% { transform: scale(1); opacity: 1; }
        }

        @keyframes fxp-txa-zoom_punch {
          0%,38% { transform: scale(1); opacity: 1; }
          48%,100% { transform: scale(1.65); opacity: 0; }
        }
        @keyframes fxp-txb-zoom_punch {
          0%,38% { transform: scale(1.45); opacity: 0; }
          48% { transform: scale(1.0); opacity: 1; }
          56% { transform: scale(1.07); opacity: 1; }
          68%,100% { transform: scale(1.0); opacity: 1; }
        }

        @keyframes fxp-txa-zoom_through {
          0%,28% { transform: scale(1); opacity: 1; filter: blur(0); }
          62%,100% { transform: scale(2.1); opacity: 0; filter: blur(6px); }
        }
        @keyframes fxp-txb-zoom_through {
          0%,28% { transform: scale(0.45); opacity: 0; filter: blur(6px); }
          62%,100% { transform: scale(1); opacity: 1; filter: blur(0); }
        }

        /* ===== Slides & Pushes ===== */
        @keyframes fxp-txa-slide { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-slide { 0%,28% { transform: translateX(100%); } 64%,100% { transform: translateX(0); } }

        @keyframes fxp-txa-slide_right { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-slide_right { 0%,28% { transform: translateX(-100%); } 64%,100% { transform: translateX(0); } }

        @keyframes fxp-txa-slide_up { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-slide_up { 0%,28% { transform: translateY(100%); } 64%,100% { transform: translateY(0); } }

        @keyframes fxp-txa-slide_down { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-slide_down { 0%,28% { transform: translateY(-100%); } 64%,100% { transform: translateY(0); } }

        @keyframes fxp-txa-push_left { 0%,28% { transform: translateX(0); } 64%,100% { transform: translateX(-100%); } }
        @keyframes fxp-txb-push_left { 0%,28% { transform: translateX(100%); } 64%,100% { transform: translateX(0); } }

        /* ===== Wipes & Slashes ===== */
        @keyframes fxp-txa-slash_wipe { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-slash_wipe {
          0%,28% { clip-path: inset(0 100% 0 0); }
          64%,100% { clip-path: inset(0 0 0 0); }
        }

        @keyframes fxp-txa-sword_slash { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-sword_slash {
          0%,30% { clip-path: polygon(0 0, 0 0, 0 0); }
          62%,100% { clip-path: polygon(0 0, 200% 0, 0 200%); }
        }

        @keyframes fxp-txa-diag_wipe { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-diag_wipe {
          0%,26% { clip-path: polygon(0 0, 0 0, -40% 100%, -40% 100%); }
          66%,100% { clip-path: polygon(0 0, 140% 0, 100% 100%, -40% 100%); }
        }

        @keyframes fxp-txa-circle_wipe { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-circle_wipe {
          0%,26% { clip-path: circle(0% at 50% 50%); }
          66%,100% { clip-path: circle(85% at 50% 50%); }
        }

        @keyframes fxp-txa-circle_close {
          0%,24% { clip-path: circle(85% at 50% 50%); opacity: 1; }
          48% { clip-path: circle(0% at 50% 50%); opacity: 1; }
          49%,100% { clip-path: circle(0% at 50% 50%); opacity: 0; }
        }
        @keyframes fxp-txb-circle_close {
          0%,48% { opacity: 0; }
          49%,100% { opacity: 1; }
        }

        /* ===== Spin, Glitch & RGB Split ===== */
        @keyframes fxp-txa-spin {
          0%,26% { transform: rotate(0deg) scale(1); opacity: 1; filter: blur(0); }
          56%,100% { transform: rotate(160deg) scale(0.45); opacity: 0; filter: blur(4px); }
        }
        @keyframes fxp-txb-spin {
          0%,26% { transform: rotate(-160deg) scale(0.45); opacity: 0; filter: blur(4px); }
          56%,100% { transform: rotate(0deg) scale(1); opacity: 1; filter: blur(0); }
        }

        @keyframes fxp-txa-glitch {
          0%,30% { opacity: 1; transform: translateX(0); }
          36% { opacity: 1; transform: translateX(-8px) skewX(-6deg); }
          44% { opacity: 0.7; transform: translateX(9px) skewX(8deg); }
          50%,100% { opacity: 0; }
        }
        @keyframes fxp-txb-glitch {
          0%,36% { opacity: 0; transform: translateX(7px); }
          44% { opacity: 1; transform: translateX(-7px) skewX(-5deg); }
          54% { opacity: 1; transform: translateX(4px) skewX(3deg); }
          64%,100% { opacity: 1; transform: translateX(0); }
        }

        @keyframes fxp-txa-rgb_split {
          0%,28% { opacity: 1; filter: none; transform: translateX(0); }
          46% { opacity: 0.5; filter: saturate(2.5) contrast(1.3); transform: translateX(-6px); }
          54%,100% { opacity: 0; }
        }
        @keyframes fxp-txb-rgb_split {
          0%,34% { opacity: 0; transform: translateX(6px); filter: saturate(2.5); }
          50% { opacity: 0.9; transform: translateX(-3px); filter: saturate(1.8); }
          64%,100% { opacity: 1; transform: translateX(0); filter: none; }
        }

        /* ===== Dramatic Reveals ===== */
        @keyframes fxp-txa-split_open { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-split_open {
          0%,28% { clip-path: inset(0 50% 0 50%); }
          64%,100% { clip-path: inset(0 0 0 0); }
        }

        @keyframes fxp-txa-curtain { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-curtain {
          0%,28% { clip-path: inset(0 49% 0 49%); transform: scale(1.06); }
          66%,100% { clip-path: inset(0 0 0 0); transform: scale(1); }
        }

        @keyframes fxp-txa-blinds { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-blinds {
          0%,26% { opacity: 0; transform: scaleY(0.15); filter: contrast(1.4); }
          64%,100% { opacity: 1; transform: scaleY(1); filter: none; }
        }

        @keyframes fxp-txa-pixel_dissolve {
          0%,26% { opacity: 1; filter: blur(0px) contrast(1); }
          50% { opacity: 0.4; filter: blur(5px) contrast(1.6) saturate(1.3); }
          66%,100% { opacity: 0; filter: blur(8px); }
        }
        @keyframes fxp-txb-pixel_dissolve {
          0%,26% { opacity: 0; filter: blur(8px) contrast(1.5); }
          50% { opacity: 0.65; filter: blur(4px) contrast(1.3); }
          68%,100% { opacity: 1; filter: blur(0px) contrast(1); }
        }

        @keyframes fxp-txa-shatter_tx { 0%,100% { opacity: 1; } }
        @keyframes fxp-txb-shatter_tx {
          0%,26% { clip-path: polygon(50% 50%, 50% 50%, 50% 50%, 50% 50%); }
          64%,100% { clip-path: polygon(50% -50%, 150% 50%, 50% 150%, -50% 50%); }
        }

        @keyframes fxp-txa-ink_wipe { 0%,46% { opacity: 1; } 50%,100% { opacity: 0; } }
        @keyframes fxp-txb-ink_wipe {
          0%,28% { clip-path: circle(0% at 35% 60%); }
          66%,100% { clip-path: circle(110% at 50% 50%); }
        }

        @keyframes fxp-txa-page_turn {
          0%,24% { transform-origin: left center; transform: rotateY(0deg); opacity: 1; }
          62%,100% { transform-origin: left center; transform: rotateY(-95deg); opacity: 0; }
        }
        @keyframes fxp-txb-page_turn {
          0%,20% { transform: scale(0.96); opacity: 0.85; }
          62%,100% { transform: scale(1); opacity: 1; }
        }

        @keyframes fxp-txa-shake_cut { 0%,45% { opacity: 1; } 46%,100% { opacity: 0; } }
        @keyframes fxp-txb-shake_cut {
          0%,45% { opacity: 0; transform: translate(0, 0) scale(1.08); }
          46% { opacity: 1; transform: translate(-7px, 5px) scale(1.10); }
          52% { opacity: 1; transform: translate(6px, -6px) scale(1.08); }
          58% { opacity: 1; transform: translate(-4px, 3px) scale(1.05); }
          66%,100% { opacity: 1; transform: translate(0, 0) scale(1); }
        }

        @keyframes fxp-txa-squeeze_h {
          0%,26% { transform: scaleX(1); opacity: 1; }
          52%,100% { transform: scaleX(0); opacity: 0; }
        }
        @keyframes fxp-txb-squeeze_h {
          0%,38% { transform: scaleX(0); opacity: 0; }
          66%,100% { transform: scaleX(1); opacity: 1; }
        }

        @keyframes fxp-txa-wind_left {
          0%,24% { transform: translateX(0); filter: blur(0); opacity: 1; }
          60%,100% { transform: translateX(-85%) skewX(-12deg); filter: blur(6px); opacity: 0; }
        }
        @keyframes fxp-txb-wind_left {
          0%,26% { transform: translateX(85%) skewX(12deg); filter: blur(6px); opacity: 0; }
          64%,100% { transform: translateX(0) skewX(0deg); filter: blur(0); opacity: 1; }
        }
      `}</style>
    </div>
  );
};
