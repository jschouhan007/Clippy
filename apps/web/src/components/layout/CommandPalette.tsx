"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  BarChart3,
  BookOpen,
  Contrast,
  Download,
  ExternalLink,
  FolderTree,
  Mic,
  Palette,
  Plus,
  ScanFace,
  Search,
  Sparkles,
  Video,
  X,
} from "lucide-react";
import { downloadFullBackup, getSavedNotebookLinks } from "@/lib/smartConnect";
import { getA11yPrefs, saveA11yPrefs } from "@/lib/a11yPrefs";
import { useStudio } from "@/components/providers/StudioProvider";

interface PaletteCommand {
  id: string;
  label: string;
  group: string;
  hint?: string;
  icon: React.ComponentType<{ className?: string }>;
  run: () => void;
}

export const CommandPalette: React.FC<{
  open: boolean;
  onClose: () => void;
  onOpenDiagnostics?: () => void;
  onOpenFolderSetup?: () => void;
}> = ({ open, onClose, onOpenDiagnostics, onOpenFolderSetup }) => {
  const router = useRouter();
  const { toast } = useStudio();
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) {
      setQuery("");
      return;
    }
    window.setTimeout(() => inputRef.current?.focus(), 20);
  }, [open]);

  const commands = useMemo<PaletteCommand[]>(() => {
    const notebooks = getSavedNotebookLinks();
    const list: PaletteCommand[] = [
      { id: "s1", label: "Open Studio 1 (Video Clips)", group: "Studios", icon: Video, run: () => router.push("/") },
      { id: "s2", label: "Open Studio 2 (Narrated Reels)", group: "Studios", icon: Mic, run: () => router.push("/studio-2") },
      { id: "s3", label: "Open Studio 3 (Manhwa Story)", group: "Studios", icon: BookOpen, run: () => router.push("/studio-3") },
      { id: "new", label: "Import New Video", group: "Studios", icon: Plus, run: () => router.push("/projects/new") },
      { id: "ft", label: "Face Trainer", group: "Tools", icon: ScanFace, run: () => router.push("/face-trainer") },
      { id: "presets", label: "Style Presets", group: "Tools", icon: Palette, run: () => router.push("/presets") },
      { id: "analytics", label: "Analytics Dashboard", group: "Tools", icon: BarChart3, run: () => router.push("/analytics") },
    ];
    if (onOpenDiagnostics) {
      list.push({
        id: "diag",
        label: "Tunnel, GPU & Notebook Settings",
        group: "System",
        hint: "Colab / Kaggle / Smart Paste",
        icon: Sparkles,
        run: onOpenDiagnostics,
      });
    }
    if (notebooks.colab) {
      list.push({
        id: "open-colab",
        label: "Launch Saved Google Colab Notebook",
        group: "Notebooks",
        icon: ExternalLink,
        run: () => window.open(notebooks.colab, "_blank", "noopener,noreferrer"),
      });
    }
    if (notebooks.kaggle) {
      list.push({
        id: "open-kaggle",
        label: "Launch Saved Kaggle T4 Notebook",
        group: "Notebooks",
        icon: ExternalLink,
        run: () => window.open(notebooks.kaggle, "_blank", "noopener,noreferrer"),
      });
    }
    if (notebooks.colabCpu) {
      list.push({
        id: "open-colab-cpu",
        label: "Launch Saved CPU Colab Notebook",
        group: "Notebooks",
        icon: ExternalLink,
        run: () => window.open(notebooks.colabCpu, "_blank", "noopener,noreferrer"),
      });
    }
    if (notebooks.kaggleCpu) {
      list.push({
        id: "open-kaggle-cpu",
        label: "Launch Saved CPU Kaggle Notebook",
        group: "Notebooks",
        icon: ExternalLink,
        run: () => window.open(notebooks.kaggleCpu, "_blank", "noopener,noreferrer"),
      });
    }
    if (onOpenFolderSetup) {
      list.push({
        id: "folders",
        label: "Set Up ClipCat Download Folders (Studio 1/2/3)",
        group: "System",
        icon: FolderTree,
        run: onOpenFolderSetup,
      });
    }
    list.push({
      id: "backup",
      label: "Export Full Settings Backup (.json)",
      group: "System",
      icon: Download,
      run: () => {
        downloadFullBackup();
        toast.success("Downloaded ClipCat settings backup JSON.");
      },
    });
    list.push({
      id: "hc",
      label: "Toggle High-Contrast Mode",
      group: "Accessibility",
      icon: Contrast,
      run: () => {
        const cur = getA11yPrefs();
        const next = { ...cur, highContrast: !cur.highContrast };
        saveA11yPrefs(next);
        toast.info(`High-Contrast Mode ${next.highContrast ? "enabled" : "disabled"}.`);
      },
    });
    list.push({
      id: "rm",
      label: "Toggle Reduced Motion",
      group: "Accessibility",
      icon: Sparkles,
      run: () => {
        const cur = getA11yPrefs();
        const next = { ...cur, reduceMotion: !cur.reduceMotion };
        saveA11yPrefs(next);
        toast.info(`Reduced Motion ${next.reduceMotion ? "enabled" : "disabled"}.`);
      },
    });
    return list;
  }, [open, router, onOpenDiagnostics, onOpenFolderSetup, toast]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) =>
        c.label.toLowerCase().includes(q) ||
        c.group.toLowerCase().includes(q) ||
        (c.hint || "").toLowerCase().includes(q)
    );
  }, [commands, query]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[120] bg-black/70 backdrop-blur-sm flex items-start justify-center pt-[12vh] px-3 sm:px-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Quick Command Palette"
    >
      <div
        className="cf-animate-enter bg-cf-panel border border-cf-border rounded-2xl max-w-lg w-full overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 py-3 border-b border-cf-border flex items-center gap-2.5 bg-cf-deep/85">
          <Search className="w-4 h-4 text-cf-accent shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "Enter" && filtered[0]) {
                onClose();
                filtered[0].run();
              }
            }}
            placeholder="Jump to studio, notebook, backup, or accessibility..."
            className="flex-1 bg-transparent text-sm text-cf-text placeholder:text-cf-dim focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded-lg text-cf-muted hover:text-cf-text cursor-pointer"
            aria-label="Close command palette"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-[55vh] overflow-y-auto p-2 space-y-1">
          {filtered.length === 0 ? (
            <div className="py-8 text-center text-xs text-cf-dim">No matching commands.</div>
          ) : (
            filtered.map((cmd) => {
              const Icon = cmd.icon;
              return (
                <button
                  key={cmd.id}
                  type="button"
                  onClick={() => {
                    onClose();
                    cmd.run();
                  }}
                  className="w-full flex items-center justify-between gap-2.5 px-3 py-2.5 rounded-xl text-left text-xs hover:bg-cf-raised/80 transition-colors cursor-pointer"
                >
                  <span className="flex items-center gap-2.5 min-w-0">
                    <Icon className="w-4 h-4 text-cf-accent shrink-0" />
                    <span className="text-cf-text font-medium truncate">{cmd.label}</span>
                  </span>
                  <span className="text-[10px] font-mono text-cf-dim shrink-0">{cmd.group}</span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
