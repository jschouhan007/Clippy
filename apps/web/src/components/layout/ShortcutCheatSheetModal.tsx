"use client";

import React from "react";
import { Keyboard, Smartphone, X } from "lucide-react";

const DESKTOP_SHORTCUTS = [
  { keys: "Ctrl + K", desc: "Open Quick Command Palette" },
  { keys: "?", desc: "Open this Keyboard Shortcuts guide" },
  { keys: "↑ / ↓", desc: "Scroll panels inside Studio 3 Picker" },
  { keys: "Enter / Space", desc: "Capture or toggle-select current panel" },
  { keys: "Esc", desc: "Undo last pick / close open modal" },
  { keys: "← / →", desc: "Prev / Next panel in Gallery & Preview" },
  { keys: "Delete", desc: "Move active panel to Trash Bin" },
];

const MOBILE_GESTURES = [
  { keys: "Swipe ← / →", desc: "Jump next / previous panel in Split/Selected view" },
  { keys: "Double-Tap", desc: "Capture current 9:16 view with haptic buzz" },
  { keys: "Bottom Tabs", desc: "One-thumb switch across Studios 1–3, Trainer, Presets, Stats" },
  { keys: "Mini Bar", desc: "Floating Play / jump-to-picker pill when scrolled down" },
];

export const ShortcutCheatSheetModal: React.FC<{
  open: boolean;
  onClose: () => void;
}> = ({ open, onClose }) => {
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[125] bg-black/75 backdrop-blur-md flex items-end sm:items-center justify-center p-0 sm:p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Keyboard Shortcuts and Touch Gestures"
    >
      <div
        className="cf-animate-enter bg-cf-panel border border-cf-border rounded-t-2xl sm:rounded-2xl max-w-md w-full overflow-hidden shadow-2xl pb-[env(safe-area-inset-bottom)] sm:pb-0"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-3.5 border-b border-cf-border bg-cf-deep/90 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Keyboard className="w-4 h-4 text-cf-accent" />
            <h3 className="text-sm font-bold text-cf-text">Shortcuts &amp; Gestures</h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-full text-cf-muted hover:text-cf-text hover:bg-cf-raised cursor-pointer"
            aria-label="Close shortcuts guide"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-4 text-xs max-h-[75dvh] overflow-y-auto">
          <div className="space-y-1.5">
            <div className="text-[10px] font-mono uppercase tracking-wider text-cf-accent">
              Desktop Keyboard
            </div>
            {DESKTOP_SHORTCUTS.map((s) => (
              <div
                key={s.keys}
                className="flex items-center justify-between gap-3 py-1.5 border-b border-cf-border/45 last:border-b-0"
              >
                <span className="text-cf-muted">{s.desc}</span>
                <kbd className="px-2 py-0.5 rounded-md bg-cf-deep border border-cf-border text-[10px] font-mono text-cf-text shrink-0">
                  {s.keys}
                </kbd>
              </div>
            ))}
          </div>

          <div className="space-y-1.5">
            <div className="text-[10px] font-mono uppercase tracking-wider text-cf-accent flex items-center gap-1">
              <Smartphone className="w-3 h-3" /> Android / Mobile Touch
            </div>
            {MOBILE_GESTURES.map((g) => (
              <div
                key={g.keys}
                className="flex items-center justify-between gap-3 py-1.5 border-b border-cf-border/45 last:border-b-0"
              >
                <span className="text-cf-muted">{g.desc}</span>
                <span className="px-2 py-0.5 rounded-md bg-cf-moss/50 border border-cf-accent/35 text-[10px] font-mono text-cf-accent shrink-0">
                  {g.keys}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
