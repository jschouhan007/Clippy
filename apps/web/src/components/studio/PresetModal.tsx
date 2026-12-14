"use client";

import React, { useState } from "react";
import { Palette, X, Copy, Check, Upload, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { StylePreset } from "@/types";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

interface PresetModalProps {
  currentConfig: {
    caption_style: string;
    visual_effect: string;
    platform: string;
    fx_style: string;
    burn_captions: boolean;
    punch_in: boolean;
    tighten_silence: boolean;
    pad_colour: string;
    music_path?: string | null;
    caption_font_size?: number | null;
  };
  onClose: () => void;
  onSaved: (preset: StylePreset) => void;
}

export const PresetModal: React.FC<PresetModalProps> = ({
  currentConfig,
  onClose,
  onSaved,
}) => {
  const { toast } = useStudio();
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);
  const [importJson, setImportJson] = useState("");
  const [mode, setMode] = useState<"save" | "import">("save");

  const slugify = (s: string) =>
    s
      .toLowerCase()
      .trim()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_|_$/g, "") || `preset_${Date.now()}`;

  const handleSaveCurrent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      const created = await api.createPreset({
        id: slugify(name),
        name: name.trim(),
        ...currentConfig,
      });
      toast.success(`Saved style preset "${created.name}"!`);
      onSaved(created);
      onClose();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save preset");
    } finally {
      setSaving(false);
    }
  };

  const handleImportJson = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const rawParsed: unknown = JSON.parse(importJson);
      if (!rawParsed || typeof rawParsed !== "object" || Array.isArray(rawParsed)) {
        throw new Error("Preset JSON must be a plain JSON object.");
      }
      const parsed = rawParsed as Record<string, unknown>;
      const rawName = typeof parsed.name === "string" ? parsed.name.trim() : "";
      const rawId = typeof parsed.id === "string" ? parsed.id.trim() : "";
      const hasConfigKey = [
        "caption_style",
        "font_size",
        "max_words",
        "uppercase",
        "caption_color",
        "aspect_ratio",
        "crop_strategy",
      ].some((k) => k in parsed);
      if (!rawName && !rawId && !hasConfigKey) {
        throw new Error("Preset JSON does not contain recognized style fields.");
      }
      if ("font_size" in parsed && (typeof parsed.font_size !== "number" || !Number.isFinite(parsed.font_size))) {
        throw new Error("Invalid preset field: font_size must be a number.");
      }
      if ("max_words" in parsed && (typeof parsed.max_words !== "number" || !Number.isFinite(parsed.max_words))) {
        throw new Error("Invalid preset field: max_words must be a number.");
      }
      const presetId = slugify(rawId || rawName || `imported_${Date.now()}`);
      const created = await api.createPreset({
        ...currentConfig,
        ...(parsed as Partial<typeof currentConfig>),
        id: presetId,
        name: rawName || presetId,
      });
      toast.success(`Imported preset "${created.name}"!`);
      onSaved(created);
      onClose();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Invalid JSON preset format");
    } finally {
      setSaving(false);
    }
  };

  const handleCopyJson = async () => {
    const payload = JSON.stringify(
      {
        id: slugify(name || "custom_style"),
        name: name || "Custom Studio Style",
        ...currentConfig,
      },
      null,
      2
    );
    await navigator.clipboard.writeText(payload);
    setCopiedJson(true);
    setTimeout(() => setCopiedJson(false), 2000);
    toast.info("Copied current preset JSON to clipboard");
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4">
      <div className="cf-animate-enter bg-cf-panel border border-cf-border rounded-2xl max-w-lg w-full overflow-hidden shadow-2xl">
        <div className="px-5 py-4 border-b border-cf-border bg-cf-deep/85 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="p-1.5 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent">
              <Palette className="w-4 h-4" />
            </span>
            <h3 className="text-sm font-semibold tracking-tight text-cf-text">
              Reusable Style Presets
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-full text-cf-dim hover:text-cf-text hover:bg-cf-raised transition-colors"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          <div className="flex gap-1.5 p-1 rounded-full bg-cf-deep border border-cf-border">
            <button
              type="button"
              onClick={() => setMode("save")}
              className={`flex-1 py-1.5 text-xs font-medium rounded-full border transition-all ${
                mode === "save"
                  ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                  : "border-transparent text-cf-muted hover:text-cf-text"
              }`}
            >
              Save Current Settings
            </button>
            <button
              type="button"
              onClick={() => setMode("import")}
              className={`flex-1 py-1.5 text-xs font-medium rounded-full border transition-all ${
                mode === "import"
                  ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                  : "border-transparent text-cf-muted hover:text-cf-text"
              }`}
            >
              Import Preset JSON
            </button>
          </div>

          {mode === "save" ? (
            <form onSubmit={handleSaveCurrent} className="space-y-4">
              <div>
                <label className="cf-label">Preset Name</label>
                <input
                  type="text"
                  required
                  placeholder="e.g. Alex Brand Reels v2"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="cf-input text-xs"
                />
              </div>

              <div className="p-3 rounded-lg bg-cf-deep border border-cf-border text-[11px] font-mono text-cf-muted grid grid-cols-2 gap-1.5">
                <div>
                  Platform: <strong className="text-cf-text">{currentConfig.platform}</strong>
                </div>
                <div>
                  Captions: <strong className="text-cf-text">{currentConfig.caption_style}</strong>
                </div>
                <div>
                  Subtitle Size:{" "}
                  <strong className="text-cf-text">
                    {currentConfig.caption_font_size ? `${currentConfig.caption_font_size}px` : "Theme Auto"}
                  </strong>
                </div>
                <div>
                  Filter FX: <strong className="text-cf-text">{currentConfig.visual_effect}</strong>
                </div>
                <div>
                  Edit Style: <strong className="text-cf-text">{currentConfig.fx_style}</strong>
                </div>
                <div>
                  Tighten Cuts:{" "}
                  <strong className="text-cf-text">
                    {currentConfig.tighten_silence ? "Yes" : "No"}
                  </strong>
                </div>
                <div>
                  Burn Captions:{" "}
                  <strong className="text-cf-text">
                    {currentConfig.burn_captions ? "Yes" : "No"}
                  </strong>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 pt-2 border-t border-cf-border">
                <Button type="button" variant="ghost" size="sm" onClick={handleCopyJson}>
                  {copiedJson ? (
                    <Check className="w-3.5 h-3.5 text-cf-accent" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                  Export JSON
                </Button>
                <div className="flex items-center gap-2">
                  <Button type="button" variant="secondary" size="sm" onClick={onClose}>
                    Cancel
                  </Button>
                  <Button type="submit" size="sm" disabled={saving}>
                    {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                    Save Preset
                  </Button>
                </div>
              </div>
            </form>
          ) : (
            <form onSubmit={handleImportJson} className="space-y-4">
              <div>
                <label className="cf-label">Paste Preset JSON</label>
                <textarea
                  rows={6}
                  required
                  placeholder='{"name": "Creator Clean", "caption_style": "minimal", "visual_effect": "cinematic", "platform": "youtube_shorts"}'
                  value={importJson}
                  onChange={(e) => setImportJson(e.target.value)}
                  className="cf-input font-mono text-xs"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2 border-t border-cf-border">
                <Button type="button" variant="secondary" size="sm" onClick={onClose}>
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={saving}>
                  <Upload className="w-3.5 h-3.5" />
                  Import Preset
                </Button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};
