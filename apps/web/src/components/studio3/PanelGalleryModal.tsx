"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Combine,
  Eye,
  EyeOff,
  Redo2,
  Star,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { Studio3PanelRecord } from "@/types";
import { Button } from "@/components/ui/button";
import { TunnelImage, prefetchTunnelImage } from "@/components/ui/TunnelImage";

interface PanelGalleryModalProps {
  open: boolean;
  jobId: string;
  panels: Studio3PanelRecord[];
  visiblePanels: Studio3PanelRecord[];
  selectedPanelId: string | null;
  showExcluded: boolean;
  saving: boolean;
  onToggleShowExcluded: () => void;
  onSelectPanel: (panelId: string) => void;
  onMovePanel: (realIdx: number, delta: -1 | 1) => void;
  onToggleHero: (panel: Studio3PanelRecord) => void;
  onToggleKeep: (panel: Studio3PanelRecord) => void;
  onMergeWithNext: (panelId: string) => void;
  onDeletePanel: (panelId: string) => void;
  undoCount?: number;
  redoCount?: number;
  trashCount?: number;
  onUndoDelete?: () => void;
  onRedoDelete?: () => void;
  onOpenTrash?: () => void;
  onClose: () => void;
}

function fmtKb(bytes: number): string {
  if (!bytes) return "0 KB";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${Math.round(bytes / 1024)} KB`;
}

export function PanelGalleryModal({
  open,
  jobId,
  panels,
  visiblePanels,
  selectedPanelId,
  showExcluded,
  saving,
  onToggleShowExcluded,
  onSelectPanel,
  onMovePanel,
  onToggleHero,
  onToggleKeep,
  onMergeWithNext,
  onDeletePanel,
  undoCount = 0,
  redoCount = 0,
  trashCount = 0,
  onUndoDelete,
  onRedoDelete,
  onOpenTrash,
  onClose,
}: PanelGalleryModalProps) {
  const [fillShorts, setFillShorts] = useState(false);

  const activeVisIdx = useMemo(() => {
    if (visiblePanels.length === 0) return -1;
    const found = selectedPanelId ? visiblePanels.findIndex((p) => p.id === selectedPanelId) : -1;
    return found >= 0 ? found : 0;
  }, [visiblePanels, selectedPanelId]);

  const activePanel = activeVisIdx >= 0 ? visiblePanels[activeVisIdx] : null;
  const activeRealIdx = useMemo(
    () => (activePanel ? panels.findIndex((p) => p.id === activePanel.id) : -1),
    [panels, activePanel]
  );

  // Keyboard navigation: Left/Right arrows move back/forth smoothly, Esc closes
  // (Delete key is handled cleanly by parent workspace listener with zero double-fire)
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      const tgt = e.target as HTMLElement | null;
      if (tgt && (["INPUT", "TEXTAREA", "SELECT"].includes(tgt.tagName) || tgt.isContentEditable)) {
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (visiblePanels.length === 0) return;

      if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        e.preventDefault();
        const prevIdx = Math.max(0, activeVisIdx - 1);
        onSelectPanel(visiblePanels[prevIdx].id);
      } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        e.preventDefault();
        const nextIdx = Math.min(visiblePanels.length - 1, activeVisIdx + 1);
        onSelectPanel(visiblePanels[nextIdx].id);
      } else if (e.key === "Home") {
        e.preventDefault();
        onSelectPanel(visiblePanels[0].id);
      } else if (e.key === "End") {
        e.preventDefault();
        onSelectPanel(visiblePanels[visiblePanels.length - 1].id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, visiblePanels, activeVisIdx, onSelectPanel, onClose]);

  // Silently preload adjacent panels so ArrowLeft / ArrowRight is instantaneous
  useEffect(() => {
    if (!open || activeVisIdx < 0) return;
    const neighbors = [visiblePanels[activeVisIdx - 1], visiblePanels[activeVisIdx + 1]].filter(
      Boolean
    ) as Studio3PanelRecord[];
    for (const np of neighbors) {
      prefetchTunnelImage(
        api.getStudio3PanelImageUrl(
          jobId,
          np.id,
          np.cleaned_path ? "cleaned" : "original",
          900,
          np.sha256 ? np.sha256.slice(0, 8) : ""
        )
      );
    }
  }, [open, jobId, visiblePanels, activeVisIdx]);

  // Compact 9-item filmstrip slice around current panel -> near-zero DOM overhead
  const stripItems = useMemo(() => {
    if (visiblePanels.length === 0 || activeVisIdx < 0) return [];
    const half = 4;
    let start = Math.max(0, activeVisIdx - half);
    const end = Math.min(visiblePanels.length, start + 9);
    start = Math.max(0, end - 9);
    return visiblePanels.slice(start, end).map((p, offset) => ({
      panel: p,
      visIdx: start + offset,
    }));
  }, [visiblePanels, activeVisIdx]);

  if (!open) return null;

  const mainUrl = activePanel
    ? api.getStudio3PanelImageUrl(
        jobId,
        activePanel.id,
        activePanel.cleaned_path ? "cleaned" : "original",
        900,
        activePanel.sha256 ? activePanel.sha256.slice(0, 8) : ""
      )
    : "";

  return (
    <div
      className="fixed inset-0 z-[90] bg-[#070b08]/95 flex flex-col select-none"
      role="dialog"
      aria-modal="true"
      aria-label="Panel Image Gallery"
    >
      {/* Top Lightbox Header */}
      <div className="px-4 sm:px-6 py-3 border-b border-cf-border bg-cf-panel flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-sm font-bold text-cf-text">
            {activePanel
              ? `Panel ${activeVisIdx + 1} / ${visiblePanels.length}`
              : "Panel Gallery"}
          </span>
          {activePanel && (
            <>
              <span className="text-xs font-mono text-cf-dim">
                {activePanel.id} · {activePanel.width}×{activePanel.height} ·{" "}
                {fmtKb(activePanel.file_size_bytes)}
              </span>
              {activePanel.is_hero && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40">
                  HERO
                </span>
              )}
              {activePanel.has_clear_faces && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40">
                  FACE
                </span>
              )}
              {!activePanel.kept && (
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-cf-error/15 text-cf-error border border-cf-error/40">
                  EXCLUDED
                </span>
              )}
            </>
          )}
        </div>

        <div className="flex items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => setFillShorts((v) => !v)}>
            {fillShorts ? "9:16 Shorts Crop" : "Full Panel"}
          </Button>
          <Button size="sm" variant="secondary" onClick={onToggleShowExcluded}>
            {showExcluded ? "Hide Excluded" : "Show All"}
          </Button>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent/60 hover:text-cf-accent text-xs font-semibold transition"
            aria-label="Close Gallery"
          >
            <X className="w-4 h-4" />
            Close
          </button>
        </div>
      </div>

      {/* Main Single-Image Viewport */}
      <div className="relative flex-1 min-h-0 flex items-center justify-center px-12 sm:px-20 py-3">
        <button
          type="button"
          onClick={() => activeVisIdx > 0 && onSelectPanel(visiblePanels[activeVisIdx - 1].id)}
          disabled={activeVisIdx <= 0}
          aria-label="Previous panel"
          title="Previous panel (Left Arrow)"
          className="absolute left-2 sm:left-5 top-1/2 -translate-y-1/2 p-2.5 sm:p-3 rounded-full bg-cf-panel/90 border border-cf-border text-cf-text hover:border-cf-accent hover:text-cf-accent disabled:opacity-25 transition"
        >
          <ChevronLeft className="w-6 h-6" />
        </button>

        {activePanel ? (
          fillShorts ? (
            <div className="h-full max-h-[calc(100vh-215px)] aspect-[9/16] rounded-2xl overflow-hidden border border-cf-border bg-cf-deep shadow-2xl">
              <TunnelImage
                key={`${activePanel.id}-fill-${activePanel.sha256}`}
                src={mainUrl}
                alt={activePanel.id}
                eager
                retryLabel={`${activePanel.id} failed to load`}
                className="w-full h-full object-cover"
                style={{
                  objectPosition: `${Math.round((activePanel.focal_x ?? 0.5) * 100)}% ${Math.round(
                    (activePanel.focal_y ?? 0.45) * 100
                  )}%`,
                }}
              />
            </div>
          ) : (
            <TunnelImage
              key={`${activePanel.id}-fit-${activePanel.sha256}`}
              src={mainUrl}
              alt={activePanel.id}
              eager
              retryLabel={`${activePanel.id} failed to load`}
              className="max-w-full max-h-[calc(100vh-215px)] w-auto h-auto object-contain rounded-xl border border-cf-border shadow-2xl"
            />
          )
        ) : (
          <div className="text-sm text-cf-muted">No panels available.</div>
        )}

        <button
          type="button"
          onClick={() =>
            activeVisIdx >= 0 &&
            activeVisIdx < visiblePanels.length - 1 &&
            onSelectPanel(visiblePanels[activeVisIdx + 1].id)
          }
          disabled={activeVisIdx < 0 || activeVisIdx >= visiblePanels.length - 1}
          aria-label="Next panel"
          title="Next panel (Right Arrow)"
          className="absolute right-2 sm:right-5 top-1/2 -translate-y-1/2 p-2.5 sm:p-3 rounded-full bg-cf-panel/90 border border-cf-border text-cf-text hover:border-cf-accent hover:text-cf-accent disabled:opacity-25 transition"
        >
          <ChevronRight className="w-6 h-6" />
        </button>
      </div>

      {/* Bottom Action Bar + Compact Filmstrip */}
      <div className="px-4 py-2.5 border-t border-cf-border bg-cf-panel space-y-2.5 shrink-0">
        {activePanel && (
          <div className="flex flex-wrap items-center justify-center gap-2">
            <button
              type="button"
              onClick={() => activeRealIdx > 0 && onMovePanel(activeRealIdx, -1)}
              disabled={saving || activeRealIdx <= 0}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-text hover:border-cf-accent/50 disabled:opacity-30 transition"
              title="Move panel earlier in sequence"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              Move Earlier
            </button>

            <button
              type="button"
              onClick={() =>
                activeRealIdx >= 0 &&
                activeRealIdx < panels.length - 1 &&
                onMovePanel(activeRealIdx, 1)
              }
              disabled={saving || activeRealIdx < 0 || activeRealIdx >= panels.length - 1}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-text hover:border-cf-accent/50 disabled:opacity-30 transition"
              title="Move panel later in sequence"
            >
              Move Later
              <ArrowRight className="w-3.5 h-3.5" />
            </button>

            <button
              type="button"
              onClick={() => onToggleHero(activePanel)}
              disabled={saving}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs transition ${
                activePanel.is_hero
                  ? "border-amber-400/60 bg-amber-500/15 text-amber-300"
                  : "border-cf-border bg-cf-deep text-cf-muted hover:text-amber-300"
              }`}
            >
              <Star className="w-3.5 h-3.5" />
              {activePanel.is_hero ? "Hero" : "Mark Hero"}
            </button>

            <button
              type="button"
              onClick={() => onToggleKeep(activePanel)}
              disabled={saving}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border text-xs transition ${
                activePanel.kept
                  ? "border-cf-accent/50 bg-cf-moss/30 text-cf-accent"
                  : "border-cf-error/45 bg-cf-error/10 text-cf-error"
              }`}
            >
              {activePanel.kept ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
              {activePanel.kept ? "Kept" : "Excluded"}
            </button>

            <button
              type="button"
              onClick={() => onMergeWithNext(activePanel.id)}
              disabled={saving || activeRealIdx < 0 || activeRealIdx >= panels.length - 1}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-text hover:border-cf-accent/50 disabled:opacity-30 transition"
              title="Merge vertically with next panel"
            >
              <Combine className="w-3.5 h-3.5" />
              Merge Next
            </button>

            <button
              type="button"
              onClick={() => onDeletePanel(activePanel.id)}
              disabled={saving}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-cf-error/45 bg-cf-error/10 text-xs font-medium text-cf-error hover:bg-cf-error/25 disabled:opacity-30 transition"
              title="Delete panel to Bin (Delete key)"
            >
              <Trash2 className="w-3.5 h-3.5" />
              Delete (Del)
            </button>

            {onUndoDelete && (
              <button
                type="button"
                onClick={onUndoDelete}
                disabled={saving || undoCount === 0}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-accent hover:border-cf-accent/50 disabled:opacity-30 transition"
                title="Undo delete (Ctrl+Z)"
              >
                <Undo2 className="w-3.5 h-3.5" />
                Undo
              </button>
            )}

            {onRedoDelete && (
              <button
                type="button"
                onClick={onRedoDelete}
                disabled={saving || redoCount === 0}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-accent hover:border-cf-accent/50 disabled:opacity-30 transition"
                title="Redo delete (Ctrl+Y)"
              >
                <Redo2 className="w-3.5 h-3.5" />
                Redo
              </button>
            )}

            {onOpenTrash && (
              <button
                type="button"
                onClick={onOpenTrash}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl border border-cf-border bg-cf-deep text-xs text-cf-muted hover:text-cf-text hover:border-cf-accent/50 transition"
                title="Open Deleted Panels Bin"
              >
                <Trash2 className="w-3.5 h-3.5 text-cf-accent" />
                Bin ({trashCount})
              </button>
            )}
          </div>
        )}

        {/* Lightweight 9-thumbnail window */}
        {stripItems.length > 1 && (
          <div className="flex items-center justify-center gap-1.5 overflow-hidden">
            {stripItems.map(({ panel, visIdx }) => {
              const isCur = panel.id === activePanel?.id;
              const thumbUrl = api.getStudio3PanelImageUrl(
                jobId,
                panel.id,
                "original",
                180,
                panel.sha256 ? panel.sha256.slice(0, 8) : ""
              );
              return (
                <button
                  key={panel.id}
                  type="button"
                  onClick={() => onSelectPanel(panel.id)}
                  className={`relative w-10 h-14 rounded-lg overflow-hidden border transition shrink-0 ${
                    isCur
                      ? "border-cf-accent ring-2 ring-cf-accent/50 scale-105"
                      : "border-cf-border opacity-60 hover:opacity-100"
                  }`}
                  title={`#${visIdx + 1} (${panel.id})`}
                >
                  <TunnelImage
                    src={thumbUrl}
                    alt={panel.id}
                    compact
                    eager
                    className="w-full h-full object-cover"
                  />
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
