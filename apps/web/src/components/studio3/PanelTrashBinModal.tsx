"use client";

import React, { useEffect } from "react";
import { RotateCcw, Trash2, X } from "lucide-react";
import { api } from "@/lib/api";
import { Studio3TrashedPanelRecord } from "@/types";
import { Button } from "@/components/ui/button";
import { TunnelImage } from "@/components/ui/TunnelImage";

interface PanelTrashBinModalProps {
  open: boolean;
  jobId: string;
  items: Studio3TrashedPanelRecord[];
  busy: boolean;
  onRestore: (panelId: string) => void;
  onPurgeOne: (panelId: string) => void;
  onEmptyBin: () => void;
  onClose: () => void;
}

export function PanelTrashBinModal({
  open,
  jobId,
  items,
  busy,
  onRestore,
  onPurgeOne,
  onEmptyBin,
  onClose,
}: PanelTrashBinModalProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  // Show newest deleted items at top
  const reversed = [...items].reverse();

  return (
    <div
      className="fixed inset-0 z-[95] bg-black/85 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Deleted Panels Bin"
    >
      <div className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-2xl border border-cf-border bg-cf-panel shadow-2xl overflow-hidden">
        <div className="px-4 py-3 border-b border-cf-border bg-cf-deep flex items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
              <Trash2 className="w-4 h-4 text-cf-accent" />
              Deleted Panels Bin ({items.length})
            </h2>
            <p className="text-[11px] font-mono text-cf-muted">
              Restoring returns a panel straight back to its original position in the sequence.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {items.length > 0 && (
              <Button size="sm" variant="secondary" disabled={busy} onClick={onEmptyBin}>
                Empty Bin
              </Button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-xl border border-cf-border text-cf-muted hover:text-cf-text hover:border-cf-accent/50"
              aria-label="Close Bin"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-2.5">
          {reversed.length === 0 ? (
            <div className="py-12 text-center text-xs text-cf-muted border border-dashed border-cf-border rounded-xl">
              Bin is empty. Deleted panels stay recoverable here until you empty the Bin.
            </div>
          ) : (
            reversed.map((entry) => {
              const p = entry.panel;
              const thumbUrl = api.getStudio3PanelImageUrl(
                jobId,
                p.id,
                "original",
                220,
                p.sha256 ? p.sha256.slice(0, 8) : ""
              );
              return (
                <div
                  key={`${p.id}-${entry.deleted_at}`}
                  className="flex items-center justify-between gap-3 p-2.5 rounded-xl border border-cf-border bg-cf-deep/75"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <TunnelImage
                      src={thumbUrl}
                      alt={p.id}
                      compact
                      className="w-12 h-16 object-cover rounded-lg border border-cf-border bg-cf-panel shrink-0"
                    />
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-2 text-xs">
                        <span className="font-mono font-bold text-cf-text">{p.id}</span>
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-cf-moss/40 border border-cf-accent/35 text-cf-accent">
                          Original #{entry.original_index + 1}
                        </span>
                      </div>
                      <div className="text-[11px] font-mono text-cf-dim">
                        {p.width}×{p.height} · Deleted {new Date(entry.deleted_at).toLocaleTimeString()}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      disabled={busy}
                      onClick={() => onRestore(p.id)}
                      title={`Restore back to position #${entry.original_index + 1}`}
                    >
                      <RotateCcw className="w-3.5 h-3.5" />
                      Restore #{entry.original_index + 1}
                    </Button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onPurgeOne(p.id)}
                      className="p-2 rounded-xl border border-cf-error/40 text-cf-error hover:bg-cf-error/15 disabled:opacity-40"
                      title="Delete permanently"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
