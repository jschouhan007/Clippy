"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Music,
  Upload,
  Palette,
  Volume2,
  Play,
  Pause,
  Check,
  Loader2,
  Sparkles,
  Image as ImageIcon,
} from "lucide-react";
import { api } from "@/lib/api";
import { MusicTrack, ProjectBranding } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

interface BrandingAudioPanelProps {
  projectId: string;
  onBrandingSaved?: (branding: ProjectBranding) => void;
}

const DEFAULT_BRANDING: ProjectBranding = {
  brand_color: "#6366f1",
  watermark_path: null,
  watermark_position: "top-right",
  watermark_opacity: 0.78,
  watermark_scale: 0.14,
  music_track: null,
  speech_cleanup: false,
  intro_text: null,
  outro_text: null,
  has_logo: false,
};

export const BrandingAudioPanel: React.FC<BrandingAudioPanelProps> = ({
  projectId,
  onBrandingSaved,
}) => {
  const { toast } = useStudio();
  const [branding, setBranding] = useState<ProjectBranding>(DEFAULT_BRANDING);
  const [tracks, setTracks] = useState<MusicTrack[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [uploadingMusic, setUploadingMusic] = useState(false);
  const [previewTrackId, setPreviewTrackId] = useState<string | null>(null);
  const [logoVersion, setLogoVersion] = useState(0);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      try {
        const [b, lib] = await Promise.all([
          api.getBranding(projectId),
          api.getAudioLibrary(),
        ]);
        if (!cancelled) {
          setBranding(b);
          setTracks(lib.tracks || []);
        }
      } catch (err) {
        if (!cancelled) {
          toast.error(
            err instanceof Error ? err.message : "Failed to load Branding & Audio Kit"
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
      audioRef.current?.pause();
    };
  }, [projectId, toast]);

  const toggleAudioPreview = (trackId: string) => {
    if (!audioRef.current) return;
    if (previewTrackId === trackId) {
      audioRef.current.pause();
      setPreviewTrackId(null);
      return;
    }
    audioRef.current.src = api.getAudioTrackUrl(trackId);
    audioRef.current.play().catch(() => {
      toast.error("Could not play audio preview");
    });
    setPreviewTrackId(trackId);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await api.updateBranding(projectId, {
        brand_color: branding.brand_color,
        watermark_position: branding.watermark_position,
        watermark_opacity: branding.watermark_opacity,
        watermark_scale: branding.watermark_scale,
        music_track: branding.music_track,
        speech_cleanup: branding.speech_cleanup,
        intro_text: branding.intro_text,
        outro_text: branding.outro_text,
      });
      setBranding(updated);
      onBrandingSaved?.(updated);
      toast.success("Branding & Audio Kit saved! Will apply automatically on next render.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save branding");
    } finally {
      setSaving(false);
    }
  };

  const handleLogoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingLogo(true);
    try {
      const updated = await api.uploadLogo(projectId, file);
      setBranding(updated);
      setLogoVersion((v) => v + 1);
      onBrandingSaved?.(updated);
      toast.success("Watermark logo uploaded!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Logo upload failed");
    } finally {
      setUploadingLogo(false);
    }
  };

  const handleMusicUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingMusic(true);
    try {
      const updated = await api.uploadCustomMusic(projectId, file);
      setBranding(updated);
      onBrandingSaved?.(updated);
      toast.success("Custom background track uploaded & active!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Music upload failed");
    } finally {
      setUploadingMusic(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-8 flex items-center justify-center gap-2 text-sm text-cf-muted">
        <Loader2 className="w-4 h-4 animate-spin text-cf-accent" />
        Loading Branding &amp; Audio Studio...
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <audio
        ref={audioRef}
        onEnded={() => setPreviewTrackId(null)}
        className="hidden"
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Background Music & Speech Cleanup */}
        <Card className="p-5 space-y-5">
          <div className="flex items-center gap-3 pb-3 border-b border-cf-border">
            <div className="p-2 rounded-lg bg-cf-raised border border-cf-border text-cf-accent shrink-0">
              <Music className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                Auto-Ducked Background Music
              </h3>
              <p className="text-xs text-cf-muted">
                Royalty-free procedural beds sidechain-ducked automatically behind speech.
              </p>
            </div>
          </div>

          <div className="space-y-2.5">
            {/* None Option */}
            <button
              type="button"
              onClick={() => setBranding((b) => ({ ...b, music_track: null }))}
              className={`w-full text-left p-3.5 rounded-2xl border transition-all flex items-center justify-between ${
                !branding.music_track
                  ? "border-cf-accent/55 bg-cf-moss/65 shadow-sm"
                  : "border-cf-border bg-cf-deep/60 hover:bg-cf-raised/40"
              }`}
            >
              <div>
                <div className="text-xs font-semibold text-cf-text">
                  No Background Music
                </div>
                <div className="text-[11px] text-cf-dim">
                  Keep voice/original dialogue track dry
                </div>
              </div>
              {!branding.music_track && <Check className="w-4 h-4 text-cf-accent" />}
            </button>

            {/* Procedural Library Tracks */}
            {tracks.map((track) => {
              const selected = branding.music_track === track.id;
              const playing = previewTrackId === track.id;
              return (
                <div
                  key={track.id}
                  className={`p-3.5 rounded-2xl border transition-all flex items-center justify-between gap-3 ${
                    selected
                      ? "border-cf-accent/55 bg-cf-moss/65 shadow-sm"
                      : "border-cf-border bg-cf-deep/60 hover:bg-cf-raised/40"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() =>
                      setBranding((b) => ({ ...b, music_track: track.id }))
                    }
                    className="flex-1 text-left min-w-0"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-cf-text">
                        {track.name}
                      </span>
                      <span className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted">
                        {track.mood} · {track.bpm} BPM
                      </span>
                    </div>
                    <p className="text-[11px] text-cf-muted mt-0.5 truncate">
                      {track.description}
                    </p>
                  </button>

                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() => toggleAudioPreview(track.id)}
                      className="p-2 rounded-lg bg-cf-panel border border-cf-border hover:bg-cf-raised text-cf-text transition-colors"
                      title={playing ? "Stop preview" : "Preview audio"}
                      aria-label={playing ? `Stop ${track.name}` : `Play ${track.name}`}
                    >
                      {playing ? (
                        <Pause className="w-3.5 h-3.5 text-cf-accent" />
                      ) : (
                        <Play className="w-3.5 h-3.5" />
                      )}
                    </button>
                    {selected && <Check className="w-4 h-4 text-cf-accent" />}
                  </div>
                </div>
              );
            })}

            {/* Custom Music Track Upload */}
            <div className="pt-3 flex items-center justify-between gap-3 border-t border-cf-border">
              <div className="text-xs font-mono text-cf-muted truncate">
                {branding.music_track &&
                !tracks.some((t) => t.id === branding.music_track)
                  ? "Custom track active"
                  : "Or upload your own WAV/MP3 bed"}
              </div>
              <label className="cursor-pointer inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-raised hover:bg-cf-raised-hover border border-cf-border text-xs font-medium text-cf-text transition-colors shrink-0">
                {uploadingMusic ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />
                ) : (
                  <Upload className="w-3.5 h-3.5 text-cf-accent" />
                )}
                Upload Music
                <input
                  type="file"
                  accept="audio/*"
                  onChange={handleMusicUpload}
                  className="hidden"
                />
              </label>
            </div>
          </div>

          {/* Speech Cleanup */}
          <label className="p-3.5 rounded-lg border border-cf-border bg-cf-deep flex items-center justify-between gap-3 cursor-pointer">
            <div className="flex items-start gap-2.5">
              <Volume2 className="w-4 h-4 text-cf-accent mt-0.5 shrink-0" />
              <div>
                <div className="text-xs font-semibold text-cf-text">
                  Local Speech Noise Cleanup + Loudnorm
                </div>
                <div className="text-[11px] text-cf-muted">
                  Applies FFmpeg FFT denoiser (`afftdn`) and -14 LUFS loudness normalization to spoken dialogue.
                </div>
              </div>
            </div>
            <input
              type="checkbox"
              checked={branding.speech_cleanup}
              onChange={(e) =>
                setBranding((b) => ({ ...b, speech_cleanup: e.target.checked }))
              }
              className="cf-checkbox"
            />
          </label>
        </Card>

        {/* Visual Brand Kit & Logo Watermark */}
        <Card className="p-5 space-y-5">
          <div className="flex items-center gap-3 pb-3 border-b border-cf-border">
            <div className="p-2 rounded-lg bg-cf-raised border border-cf-border text-cf-accent shrink-0">
              <Palette className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                Brand Identity &amp; Watermark
              </h3>
              <p className="text-xs text-cf-muted">
                Burn your PNG/JPG watermark and brand accent color into every exported clip.
              </p>
            </div>
          </div>

          {/* Logo Upload + Preview */}
          <div className="p-4 rounded-xl border border-dashed border-cf-border bg-cf-deep flex items-center justify-between gap-4">
            <div className="flex items-center gap-3 min-w-0">
              {branding.has_logo ? (
                <img
                  src={`${api.getLogoUrl(projectId)}?v=${logoVersion}`}
                  alt="Brand Logo"
                  className="w-12 h-12 rounded-lg object-contain bg-cf-bg p-1 border border-cf-border shrink-0"
                />
              ) : (
                <div className="w-12 h-12 rounded-lg bg-cf-panel border border-cf-border flex items-center justify-center text-cf-dim shrink-0">
                  <ImageIcon className="w-5 h-5" />
                </div>
              )}
              <div className="min-w-0">
                <div className="text-xs font-semibold text-cf-text">
                  {branding.has_logo ? "Watermark Logo Active" : "No Watermark Uploaded"}
                </div>
                <div className="text-[11px] font-mono text-cf-dim">
                  Transparent PNG recommended
                </div>
              </div>
            </div>

            <label className="cursor-pointer inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs font-semibold transition-colors shrink-0">
              {uploadingLogo ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              {branding.has_logo ? "Replace Logo" : "Upload Logo"}
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                onChange={handleLogoUpload}
                className="hidden"
              />
            </label>
          </div>

          {/* Position & Sliders */}
          <div className="space-y-4">
            <div>
              <label className="cf-label">Watermark Corner Position</label>
              <div className="grid grid-cols-2 gap-2">
                {[
                  { id: "top-left", label: "Top Left" },
                  { id: "top-right", label: "Top Right" },
                  { id: "bottom-left", label: "Bottom Left" },
                  { id: "bottom-right", label: "Bottom Right" },
                ].map((pos) => (
                  <button
                    key={pos.id}
                    type="button"
                    onClick={() =>
                      setBranding((b) => ({ ...b, watermark_position: pos.id }))
                    }
                    className={`px-3 py-2 rounded-lg text-xs font-medium border transition-colors ${
                      branding.watermark_position === pos.id
                        ? "border-cf-accent/55 bg-cf-moss text-cf-accent font-semibold"
                        : "border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text hover:bg-cf-raised/40"
                    }`}
                  >
                    {pos.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <div className="flex justify-between text-xs mb-1.5">
                  <span className="text-cf-muted">Opacity</span>
                  <span className="font-mono tabular-nums text-cf-accent">
                    {Math.round(branding.watermark_opacity * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={branding.watermark_opacity}
                  onChange={(e) =>
                    setBranding((b) => ({
                      ...b,
                      watermark_opacity: parseFloat(e.target.value),
                    }))
                  }
                  className="w-full accent-[#C1FB79] cursor-pointer"
                />
              </div>
              <div>
                <div className="flex justify-between text-xs mb-1.5">
                  <span className="text-cf-muted">Scale (% Width)</span>
                  <span className="font-mono tabular-nums text-cf-accent">
                    {Math.round(branding.watermark_scale * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0.06}
                  max={0.28}
                  step={0.02}
                  value={branding.watermark_scale}
                  onChange={(e) =>
                    setBranding((b) => ({
                      ...b,
                      watermark_scale: parseFloat(e.target.value),
                    }))
                  }
                  className="w-full accent-[#C1FB79] cursor-pointer"
                />
              </div>
            </div>

            {/* Brand Accent Color */}
            <div className="flex items-center justify-between gap-3 pt-1">
              <div>
                <div className="text-xs font-semibold text-cf-text">
                  Brand Caption Highlight Color
                </div>
                <div className="text-[11px] text-cf-dim">
                  Applies to spoken word highlight in ASS subtitles
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  value={branding.brand_color || "#6366f1"}
                  onChange={(e) =>
                    setBranding((b) => ({ ...b, brand_color: e.target.value }))
                  }
                  className="w-9 h-8 rounded-md cursor-pointer border border-cf-border bg-cf-deep p-0.5"
                />
                <input
                  type="text"
                  value={branding.brand_color || "#6366f1"}
                  onChange={(e) =>
                    setBranding((b) => ({ ...b, brand_color: e.target.value }))
                  }
                  className="cf-input w-24 py-1.5 text-xs font-mono"
                />
              </div>
            </div>

            {/* Intro / Outro Bumper Notes */}
            <div className="grid grid-cols-2 gap-3 pt-1">
              <div>
                <label className="cf-label">Intro Bumper Tag</label>
                <input
                  type="text"
                  placeholder="e.g. CLIPCAT PODCAST"
                  value={branding.intro_text || ""}
                  onChange={(e) =>
                    setBranding((b) => ({
                      ...b,
                      intro_text: e.target.value || null,
                    }))
                  }
                  className="cf-input py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="cf-label">Outro CTA Tag</label>
                <input
                  type="text"
                  placeholder="e.g. Follow for Part 2"
                  value={branding.outro_text || ""}
                  onChange={(e) =>
                    setBranding((b) => ({
                      ...b,
                      outro_text: e.target.value || null,
                    }))
                  }
                  className="cf-input py-1.5 text-xs"
                />
              </div>
            </div>
          </div>

          <div className="pt-3 border-t border-cf-border flex justify-end">
            <Button onClick={handleSave} disabled={saving}>
              {saving ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
              Save Branding &amp; Audio Kit
            </Button>
          </div>
        </Card>
      </div>
    </div>
  );
};
