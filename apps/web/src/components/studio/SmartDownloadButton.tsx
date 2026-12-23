"use client";

import React, { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import {
  ClipStudioKey,
  getDownloadFolderPrefs,
  saveClipToStudioFolder,
} from "@/lib/clipFolderStorage";
import { DownloadFolderModal } from "@/components/studio/DownloadFolderModal";
import { useStudio } from "@/components/providers/StudioProvider";

export const SmartDownloadButton: React.FC<{
  sourceUrl: string;
  fileName: string;
  studio: ClipStudioKey;
  label?: string;
  className?: string;
  title?: string;
}> = ({ sourceUrl, fileName, studio, label = "Download", className, title }) => {
  const { toast } = useStudio();
  const [busy, setBusy] = useState(false);
  const [askFolder, setAskFolder] = useState(false);

  const runSave = async () => {
    setBusy(true);
    try {
      const res = await saveClipToStudioFolder({ sourceUrl, fileName, studio });
      if (res.savedVia === "fs_api") {
        toast.success(`Saved to ${res.displayPath}`);
      } else {
        toast.success(`Downloaded ${res.fileName}`);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Download failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleClick = async () => {
    const prefs = getDownloadFolderPrefs();
    if (!prefs?.configured) {
      setAskFolder(true);
      return;
    }
    await runSave();
  };

  return (
    <>
      <button
        type="button"
        disabled={busy}
        onClick={handleClick}
        title={title || "Save into ClipCat Clips studio subfolder"}
        className={
          className ||
          "inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-raised hover:bg-cf-accent hover:text-cf-accent-ink border border-cf-border text-xs font-semibold text-cf-text transition-colors cursor-pointer disabled:opacity-50"
        }
      >
        {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
        {label}
      </button>

      <DownloadFolderModal
        open={askFolder}
        onClose={() => setAskFolder(false)}
        onReady={async () => {
          setAskFolder(false);
          await runSave();
        }}
        onSkipOnce={async () => {
          setAskFolder(false);
          await runSave();
        }}
      />
    </>
  );
};
