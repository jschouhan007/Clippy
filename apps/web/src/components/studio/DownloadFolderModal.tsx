"use client";

import React, { useState } from "react";
import {
  CheckCircle2,
  FolderPlus,
  FolderTree,
  Loader2,
  Smartphone,
  X,
} from "lucide-react";
import {
  DEFAULT_ROOT_FOLDER_NAME,
  DownloadFolderPrefs,
  setupDefaultClipFolders,
  STUDIO_SUBFOLDER_NAMES,
  supportsDirectoryPicker,
} from "@/lib/clipFolderStorage";
import { Button } from "@/components/ui/button";

export const DownloadFolderModal: React.FC<{
  open: boolean;
  onClose: () => void;
  onReady: (prefs: DownloadFolderPrefs) => void;
  onSkipOnce?: () => void;
}> = ({ open, onClose, onReady, onSkipOnce }) => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const canPickDir = supportsDirectoryPicker();

  const handleApprove = async () => {
    setBusy(true);
    setError(null);
    try {
      const prefs = await setupDefaultClipFolders();
      onReady(prefs);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setError("Folder selection was cancelled. Tap Allow & Create Folders whenever you're ready.");
      } else {
        setError(err instanceof Error ? err.message : "Could not set up folders.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[115] bg-black/75 backdrop-blur-md flex items-end sm:items-center justify-center p-0 sm:p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Set Up ClipCat Download Folders"
    >
      <div
        className="cf-animate-enter bg-cf-panel border border-cf-border rounded-t-2xl sm:rounded-2xl max-w-md w-full overflow-hidden shadow-2xl pb-[env(safe-area-inset-bottom)] sm:pb-0"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-4 border-b border-cf-border bg-cf-deep/90 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <span className="p-2 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent">
              <FolderPlus className="w-4 h-4" />
            </span>
            <div>
              <h3 className="text-sm font-bold text-cf-text">
                Create Default Clip Folders?
              </h3>
              <p className="text-[11px] text-cf-dim">
                One-time permission to keep each studio&apos;s clips separated
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-full text-cf-muted hover:text-cf-text hover:bg-cf-raised cursor-pointer"
            aria-label="Close folder permission dialog"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4 text-xs">
          <p className="text-cf-muted leading-relaxed">
            ClipCat will organize your generated MP4 clips inside a single{" "}
            <strong className="text-cf-text">{DEFAULT_ROOT_FOLDER_NAME}</strong> folder with
            3 separate subfolders:
          </p>

          <div className="p-3.5 rounded-xl bg-cf-deep border border-cf-border font-mono text-[11px] space-y-1.5">
            <div className="flex items-center gap-2 text-cf-accent font-semibold">
              <FolderTree className="w-3.5 h-3.5" />
              <span>{DEFAULT_ROOT_FOLDER_NAME}/</span>
            </div>
            <div className="pl-5 text-cf-text">├── {STUDIO_SUBFOLDER_NAMES.studio1}/ <span className="text-cf-dim">(Long-to-Shorts Clips)</span></div>
            <div className="pl-5 text-cf-text">├── {STUDIO_SUBFOLDER_NAMES.studio2}/ <span className="text-cf-dim">(Narrated Reels)</span></div>
            <div className="pl-5 text-cf-text">└── {STUDIO_SUBFOLDER_NAMES.studio3}/ <span className="text-cf-dim">(Manhwa Story Reels)</span></div>
          </div>

          {!canPickDir && (
            <div className="p-3 rounded-xl bg-cf-moss/25 border border-cf-accent/35 text-[11px] text-cf-muted flex items-start gap-2">
              <Smartphone className="w-4 h-4 text-cf-accent shrink-0 mt-0.5" />
              <span>
                Your mobile browser restricts automatic subfolder creation from web apps. ClipCat
                will save downloads to your phone&apos;s <strong>Downloads</strong> folder with clear
                prefixes (<code className="text-cf-accent">ClipCat_Studio1_...</code>,{" "}
                <code className="text-cf-accent">ClipCat_Studio2_...</code>,{" "}
                <code className="text-cf-accent">ClipCat_Studio3_...</code>) so you can filter or
                move each studio effortlessly.
              </span>
            </div>
          )}

          {error && (
            <div className="px-3 py-2 rounded-lg bg-cf-warn/10 border border-cf-warn/40 text-cf-warn text-[11px]">
              {error}
            </div>
          )}
        </div>

        <div className="px-5 py-3.5 border-t border-cf-border bg-cf-deep/75 flex flex-wrap items-center justify-end gap-2">
          {onSkipOnce && (
            <Button size="sm" variant="secondary" disabled={busy} onClick={onSkipOnce}>
              Download Normally
            </Button>
          )}
          <Button size="sm" disabled={busy} onClick={handleApprove}>
            {busy ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="w-3.5 h-3.5" />
            )}
            {canPickDir ? "Allow & Create Folders" : "Got It, Save Organized"}
          </Button>
        </div>
      </div>
    </div>
  );
};
