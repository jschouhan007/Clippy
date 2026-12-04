"use client";

import React, { useEffect, useState } from "react";
import { Palette, Trash2, Download, Plus, Loader2, Check } from "lucide-react";
import { api } from "@/lib/api";
import { StylePreset } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { PresetModal } from "@/components/studio/PresetModal";
import { useStudio } from "@/components/providers/StudioProvider";
import { AuthGuard } from "@/components/auth/AuthGuard";

function PresetsContent() {
  const { toast } = useStudio();
  const [presets, setPresets] = useState<Record<string, StylePreset>>({});
  const [loading, setLoading] = useState(true);
  const [showModal, setShowModal] = useState(false);

  const loadPresets = async () => {
    setLoading(true);
    try {
      const data = await api.getPresets();
      setPresets(data);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to load presets");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPresets();
  }, []);

  const handleDelete = async (id: string) => {
    try {
      await api.deletePreset(id);
      toast.info(`Deleted custom preset "${id}"`);
      loadPresets();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Cannot delete builtin preset");
    }
  };

  const handleExportPreset = (preset: StylePreset) => {
    const blob = new Blob([JSON.stringify(preset, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${preset.id}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Downloaded ${preset.id}.json`);
  };

  const entries = Object.values(presets);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-5 border-b border-cf-border">
        <div>
          <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text flex items-center gap-2.5">
            <span className="p-2 rounded-lg bg-cf-raised border border-cf-border text-cf-accent">
              <Palette className="w-5 h-5" />
            </span>
            Creator Style Presets
          </h1>
          <p className="text-sm text-cf-muted mt-1.5">
            Reusable caption, framing, color, and pacing profiles synced directly across Studio workspaces.
          </p>
        </div>

        <Button onClick={() => setShowModal(true)} className="self-start">
          <Plus className="w-4 h-4" />
          New / Import Preset
        </Button>
      </div>

      {loading ? (
        <div className="py-16 flex justify-center">
          <Loader2 className="w-7 h-7 animate-spin text-cf-accent" />
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {entries.map((p) => (
            <Card key={p.id} className="p-5 flex flex-col justify-between gap-4">
              <div className="space-y-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="text-base font-semibold tracking-tight text-cf-text truncate">
                      {p.name}
                    </h3>
                    <span className="text-[11px] font-mono text-cf-dim">
                      id: {p.id}
                    </span>
                  </div>
                  <span
                    className={`cf-badge-mono shrink-0 ${
                      p.builtin
                        ? "bg-cf-raised text-cf-muted border-cf-border"
                        : "bg-cf-moss text-cf-accent border-cf-accent/35"
                    }`}
                  >
                    {p.builtin ? "Built-in" : "Custom"}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2.5 text-xs bg-cf-deep p-3 rounded-lg border border-cf-border">
                  <div>
                    <span className="text-[10px] font-mono uppercase tracking-wider text-cf-dim block">
                      Platform
                    </span>
                    <span className="font-semibold text-cf-text capitalize">
                      {p.platform.replace("_", " ")}
                    </span>
                  </div>
                  <div>
                    <span className="text-[10px] font-mono uppercase tracking-wider text-cf-dim block">
                      Captions
                    </span>
                    <span className="font-semibold text-cf-text font-mono">
                      {p.caption_style}
                    </span>
                  </div>
                  <div>
                    <span className="text-[10px] font-mono uppercase tracking-wider text-cf-dim block">
                      Filter FX
                    </span>
                    <span className="font-semibold text-cf-text font-mono">
                      {p.visual_effect}
                    </span>
                  </div>
                  <div>
                    <span className="text-[10px] font-mono uppercase tracking-wider text-cf-dim block">
                      Pacing
                    </span>
                    <span className="font-semibold text-cf-text font-mono">
                      {p.fx_style}
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  {p.burn_captions && (
                    <span className="cf-badge-mono bg-cf-moss/65 border-cf-border text-cf-text">
                      <Check className="w-3 h-3 text-cf-accent" /> Burn Captions
                    </span>
                  )}
                  {p.punch_in && (
                    <span className="cf-badge-mono bg-cf-moss/65 border-cf-border text-cf-text">
                      <Check className="w-3 h-3 text-cf-accent" /> Punch-in Zoom
                    </span>
                  )}
                  {p.tighten_silence && (
                    <span className="cf-badge-mono bg-cf-moss/65 border-cf-border text-cf-text">
                      <Check className="w-3 h-3 text-cf-accent" /> Silence Tighten
                    </span>
                  )}
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 pt-3 border-t border-cf-border">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => handleExportPreset(p)}
                >
                  <Download className="w-3.5 h-3.5" />
                  Export JSON
                </Button>
                {!p.builtin && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => handleDelete(p.id)}
                    className="text-cf-dim hover:text-cf-error hover:bg-cf-error/10"
                    title="Delete custom preset"
                  >
                    <Trash2 className="w-4 h-4" />
                  </Button>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      {showModal && (
        <PresetModal
          currentConfig={{
            caption_style: "bold_hook",
            visual_effect: "none",
            platform: "tiktok",
            fx_style: "punchy",
            burn_captions: true,
            punch_in: true,
            tighten_silence: true,
            pad_colour: "#000000",
          }}
          onClose={() => setShowModal(false)}
          onSaved={() => loadPresets()}
        />
      )}
    </div>
  );
}

export default function PresetsPage() {
  return (
    <AuthGuard requireSubscription>
      <PresetsContent />
    </AuthGuard>
  );
}
