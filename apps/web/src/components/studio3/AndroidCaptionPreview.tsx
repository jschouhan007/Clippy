"use client";

import React, { useState } from "react";
import { Eye, EyeOff, Maximize2, Minimize2 } from "lucide-react";
import { TunnelImage } from "@/components/ui/TunnelImage";

export interface AndroidCaptionPreviewProps {
  sampleText: string;
  fontName: string;
  fontSizePx: number; // Real 1080x1920 export font size (24..110)
  position: "bottom_safe" | "middle" | "top_safe";
  primaryColor: string;
  highlightColor: string;
  outlineColor?: string;
  outlineWidth?: number;
  backgroundUrl?: string | null;
  boxBg?: string;
  glowHex?: string;
  uppercase?: boolean;
  italic?: boolean;
  mono?: boolean;
  serif?: boolean;
}

/**
 * Simulated 9:16 Android Shorts screen showing how large/small captions will actually look
 * relative to a real 1080x1920 video frame and YouTube Shorts / Reels UI safe zones.
 */
export const AndroidCaptionPreview: React.FC<AndroidCaptionPreviewProps> = ({
  sampleText,
  fontName,
  fontSizePx,
  position,
  primaryColor,
  highlightColor,
  outlineColor = "#000000",
  outlineWidth = 4,
  backgroundUrl,
  boxBg,
  glowHex,
  uppercase = false,
  italic = false,
  mono = false,
  serif = false,
}) => {
  const [expanded, setExpanded] = useState(false);
  const [showUiOverlay, setShowUiOverlay] = useState(true);

  // Simulated phone viewport width in CSS px; scales fontSizePx 1:1 with 1080px export width
  // (Libass PlayResX=1080 font height is slightly taller than CSS em, so *1.15 gives faithful visual match)
  const frameW = expanded ? 252 : 190;
  const scaleFactor = (frameW / 1080) * 1.15;
  const liveCssPx = Math.max(6, Math.round(fontSizePx * scaleFactor * 10) / 10);
  const strokePx = Math.max(0.5, Math.min(2.4, outlineWidth * (frameW / 1080) * 1.4));

  // Keep preview crisp with 3-5 words like a real Shorts caption chunk
  const rawWords = (sampleText || "Watch what happens next").trim().split(/\s+/).filter(Boolean);
  const words = rawWords.slice(0, 6);
  const hiIdx = Math.min(1, Math.max(0, words.length - 1));

  const posClass =
    position === "top_safe"
      ? "top-[12%]"
      : position === "middle"
        ? "top-1/2 -translate-y-1/2"
        : "bottom-[23%]";

  return (
    <div className="flex flex-col items-center gap-2 pt-1">
      <div className="w-full flex items-center justify-between text-[10px] font-mono text-cf-dim">
        <span>Android 9:16 Live Preview ({Math.round(fontSizePx)}px @ 1080p)</span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setShowUiOverlay((v) => !v)}
            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-cf-surface border border-cf-border text-cf-muted hover:text-cf-text cursor-pointer"
            title="Toggle Shorts/Reels UI overlay"
          >
            {showUiOverlay ? <Eye className="w-2.5 h-2.5" /> : <EyeOff className="w-2.5 h-2.5" />}
            UI
          </button>
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-cf-surface border border-cf-border text-cf-muted hover:text-cf-accent cursor-pointer"
            title={expanded ? "Compact phone preview" : "Larger phone preview"}
          >
            {expanded ? <Minimize2 className="w-2.5 h-2.5" /> : <Maximize2 className="w-2.5 h-2.5" />}
            {expanded ? "Smaller" : "Larger"}
          </button>
        </div>
      </div>

      {/* Simulated Android Phone Bezel */}
      <div
        style={{ width: `${frameW}px` }}
        className="relative aspect-[9/16] rounded-[24px] border-[3px] border-neutral-700 bg-black overflow-hidden shadow-[0_14px_34px_-10px_rgba(0,0,0,0.9)] transition-all duration-200 select-none"
      >
        {/* Background artwork (actual active/selected panel if available) */}
        {backgroundUrl ? (
          <TunnelImage
            src={backgroundUrl}
            alt="Caption preview backdrop"
            eager
            fillContainer
            className="w-full h-full object-cover opacity-85"
          />
        ) : (
          <div className="w-full h-full bg-gradient-to-b from-[#16202a] via-[#10161d] to-[#080a0d]" />
        )}

        {/* Subtle legibility vignette */}
        <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-black/35 via-transparent to-black/60" />

        {/* Android punch-hole camera & status bar */}
        <div className="pointer-events-none absolute inset-x-0 top-1.5 flex items-center justify-center z-20">
          <div className="w-2 h-2 rounded-full bg-neutral-900 ring-1 ring-neutral-700/80" />
        </div>

        {/* Simulated YouTube Shorts / Reels UI Overlay */}
        {showUiOverlay && (
          <>
            <div className="pointer-events-none absolute right-1.5 bottom-[20%] flex flex-col items-center gap-2 opacity-65 z-10">
              <div className="w-4 h-4 rounded-full bg-white/80" />
              <div className="w-3.5 h-3.5 rounded-full bg-white/70" />
              <div className="w-3.5 h-3.5 rounded-full bg-white/70" />
              <div className="w-3.5 h-3.5 rounded bg-white/60" />
            </div>
            <div className="pointer-events-none absolute left-2 right-8 bottom-3.5 space-y-1 opacity-70 z-10">
              <div className="flex items-center gap-1">
                <div className="w-3.5 h-3.5 rounded-full bg-white/80" />
                <div className="h-1.5 w-14 rounded-full bg-white/75" />
              </div>
              <div className="h-1.5 w-24 rounded-full bg-white/55" />
            </div>
          </>
        )}

        {/* LIVE PROPORTIONAL CAPTION LAYER */}
        <div
          className={`pointer-events-none absolute inset-x-2 ${posClass} flex justify-center z-20 transition-all duration-150`}
        >
          <div
            className={`max-w-[92%] px-1.5 py-0.5 rounded text-center font-extrabold leading-[1.12] tracking-tight break-words ${
              italic ? "italic" : ""
            } ${mono ? "font-mono" : ""} ${serif ? "font-serif font-semibold" : ""}`}
            style={{
              fontFamily: fontName,
              fontSize: `${liveCssPx}px`,
              backgroundColor: boxBg || "transparent",
              color: primaryColor,
              WebkitTextStroke: strokePx > 0.2 ? `${strokePx}px ${outlineColor}` : undefined,
              paintOrder: "stroke fill",
              textShadow: glowHex
                ? `0 0 ${Math.max(4, liveCssPx * 0.4)}px ${glowHex}, 0 1px 2px #000`
                : "0 1px 2px rgba(0,0,0,0.95)",
            }}
          >
            {words.map((w, i) => (
              <span
                key={`${w}_${i}`}
                className="inline-block mx-[0.14em]"
                style={{ color: i === hiIdx ? highlightColor : primaryColor }}
              >
                {uppercase ? w.toUpperCase() : w}
              </span>
            ))}
          </div>
        </div>

        {/* Bottom Android gesture pill */}
        <div className="pointer-events-none absolute bottom-1 inset-x-0 flex justify-center z-20">
          <div className="w-12 h-[3px] rounded-full bg-white/55" />
        </div>
      </div>

      <div className="text-[10px] font-mono text-cf-dim text-center">
        Scaled to exact <span className="text-cf-accent">9:16</span> phone proportions · Position:{" "}
        <span className="text-cf-text">{position.replace("_", " ")}</span>
      </div>
    </div>
  );
};
