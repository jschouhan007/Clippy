"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Copy,
  Download,
  Film,
  Image as ImageIcon,
  Info,
  Loader2,
  Music,
  Play,
  Plus,
  RefreshCw,
  Save,
  Smartphone,
  Sparkles,
  Upload,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import {
  Studio3AspectRatio,
  Studio3CaptionRenderConfig,
  Studio3CaptionStyleMode,
  Studio3Job,
  Studio3NarrationScript,
  Studio3PresetPack,
  Studio3RetentionWarning,
  Studio3TimelineEdit,
} from "@/types";
import { Button } from "@/components/ui/button";
import { TunnelImage } from "@/components/ui/TunnelImage";
import { TunnelVideo } from "@/components/ui/TunnelMedia";
import { AndroidCaptionPreview } from "@/components/studio3/AndroidCaptionPreview";
import { fetchTunnelBlob } from "@/lib/tunnelMedia";
import { SmartDownloadButton } from "@/components/studio/SmartDownloadButton";
import { useStudio } from "@/components/providers/StudioProvider";

interface CaptionStylePresetItem {
  id: Studio3CaptionStyleMode;
  label: string;
  font_name: string;
  font_size: number;
  primary_color: string;
  highlight_color: string;
  outline_color: string;
  outline_width: number;
  shadow: number;
  uppercase: boolean;
  emojis: boolean;
}

const CAPTION_FONTS = [
  "Arial Black",
  "Impact",
  "Segoe UI Black",
  "Segoe UI",
  "Arial",
  "Trebuchet MS",
  "Georgia",
  "Consolas",
] as const;

const CAPTION_STYLES: CaptionStylePresetItem[] = [
  { id: "tiktok_pop", label: "TikTok Lime Pop", font_name: "Arial Black", font_size: 58, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 5, shadow: 3, uppercase: true, emojis: true },
  { id: "fire_gradient", label: "Viral Flame Pop", font_name: "Arial Black", font_size: 58, primary_color: "#FFFFFF", highlight_color: "#FF7B00", outline_color: "#000000", outline_width: 5, shadow: 3, uppercase: true, emojis: true },
  { id: "retro_arcade", label: "Retro Tech Terminal", font_name: "Consolas", font_size: 48, primary_color: "#98FFB0", highlight_color: "#FFFF00", outline_color: "#0B190E", outline_width: 3, shadow: 2, uppercase: true, emojis: false },
  { id: "hormozi", label: "Hormozi Punch", font_name: "Arial", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#00FF66", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: true, emojis: true },
  { id: "hormozi_pill", label: "Hormozi Pill Backdrop", font_name: "Arial Black", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#FFE500", outline_color: "#141412", outline_width: 10, shadow: 0, uppercase: true, emojis: true },
  { id: "mrbeast", label: "MrBeast Bold", font_name: "Arial", font_size: 56, primary_color: "#FFFF00", highlight_color: "#FF2A2A", outline_color: "#000000", outline_width: 5, shadow: 3, uppercase: true, emojis: true },
  { id: "beast_slam", label: "Impact Slam", font_name: "Impact", font_size: 64, primary_color: "#FFFF00", highlight_color: "#FF3300", outline_color: "#000000", outline_width: 6, shadow: 4, uppercase: true, emojis: true },
  { id: "neon_cyber", label: "Neon Cyber", font_name: "Trebuchet MS", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#00FFFF", outline_color: "#FF00C8", outline_width: 3, shadow: 5, uppercase: true, emojis: true },
  { id: "neon_lime", label: "Neon Lime", font_name: "Segoe UI Black", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#183018", outline_width: 4, shadow: 4, uppercase: true, emojis: true },
  { id: "glass_box", label: "Glass Pill Box", font_name: "Segoe UI", font_size: 46, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#191814", outline_width: 10, shadow: 0, uppercase: false, emojis: false },
  { id: "serif_editorial", label: "Serif Editorial", font_name: "Georgia", font_size: 50, primary_color: "#F2F8F8", highlight_color: "#FFE07B", outline_color: "#121212", outline_width: 2, shadow: 3, uppercase: false, emojis: false },
  { id: "creator_mint", label: "Creator Mint", font_name: "Segoe UI Black", font_size: 52, primary_color: "#FFFFFF", highlight_color: "#A8FF60", outline_color: "#12140D", outline_width: 4, shadow: 3, uppercase: false, emojis: true },
  { id: "karaoke_yellow", label: "Karaoke Yellow", font_name: "Arial", font_size: 52, primary_color: "#FFFFFF", highlight_color: "#FFFF00", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "karaoke_green", label: "Karaoke Lime", font_name: "Arial", font_size: 52, primary_color: "#FFFFFF", highlight_color: "#00FF00", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "bold_hook", label: "Bold Hook", font_name: "Arial", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#FFFF00", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: true, emojis: false },
  { id: "podcast", label: "Podcast Clean", font_name: "Arial", font_size: 50, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 3, shadow: 2, uppercase: false, emojis: false },
  { id: "word_pop", label: "Word-by-Word Pop", font_name: "Arial Black", font_size: 56, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "chunk_2_4", label: "2-4 Word Chunks", font_name: "Arial Black", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "karaoke", label: "Karaoke Highlight", font_name: "Arial Black", font_size: 54, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "impact_shake", label: "Shake on Impact", font_name: "Impact", font_size: 58, primary_color: "#FFFFFF", highlight_color: "#FF5E5E", outline_color: "#000000", outline_width: 5, shadow: 3, uppercase: true, emojis: false },
  { id: "typewriter", label: "Typewriter Reveal", font_name: "Trebuchet MS", font_size: 48, primary_color: "#FFFFFF", highlight_color: "#C1FB79", outline_color: "#000000", outline_width: 3, shadow: 2, uppercase: false, emojis: false },
  { id: "character_color", label: "Per-Character Colors", font_name: "Arial Black", font_size: 52, primary_color: "#FFFFFF", highlight_color: "#5CE1E6", outline_color: "#000000", outline_width: 4, shadow: 2, uppercase: false, emojis: false },
  { id: "minimal", label: "Minimal Subtle", font_name: "Arial", font_size: 42, primary_color: "#FFFFFF", highlight_color: "#FFFFFF", outline_color: "#000000", outline_width: 2, shadow: 1, uppercase: false, emojis: false },
  { id: "clean_white", label: "Clean White", font_name: "Arial", font_size: 46, primary_color: "#FFFFFF", highlight_color: "#FFFFFF", outline_color: "#000000", outline_width: 3, shadow: 2, uppercase: false, emojis: false },
];

interface RenderEffectsPanelProps {
  job: Studio3Job;
  script: Studio3NarrationScript | null;
  timeline: Studio3TimelineEdit | null;
  warnings: Studio3RetentionWarning[];
  selectedPanelId: string | null;
  busy: boolean;
  onTimelineChange: (tl: Studio3TimelineEdit, warns: Studio3RetentionWarning[]) => void;
  onJobUpdate: (job: Studio3Job) => void;
  onOpenSendToPhone: (videoUrl: string) => void;
  onOpenYouTube?: (videoUrl: string) => void;
}

export function RenderEffectsPanel({
  job,
  script,
  timeline,
  warnings,
  selectedPanelId,
  busy,
  onTimelineChange,
  onJobUpdate,
  onOpenSendToPhone,
  onOpenYouTube,
}: RenderEffectsPanelProps) {
  const { toast } = useStudio();
  const bgmInputRef = useRef<HTMLInputElement | null>(null);

  const [packs, setPacks] = useState<Studio3PresetPack[]>([]);
  const [musicTracks, setMusicTracks] = useState<{ id: string; name: string; mood: string; bpm: number }[]>([]);
  const [colorLooks, setColorLooks] = useState<string[]>(["cinematic", "high_contrast", "moody_dark", "kodak_film", "vibrant", "none"]);

  const [packId, setPackId] = useState<string>(timeline?.preset_pack_id || job.settings.preset_pack_id || "action_hype");
  const [aspectRatio, setAspectRatio] = useState<Studio3AspectRatio>(timeline?.aspect_ratio || job.settings.aspect_ratio || "9:16");
  const [fps, setFps] = useState<number>(timeline?.fps || 30);
  const [colorLook, setColorLook] = useState<string>(timeline?.color_look || "cinematic");
  const [musicTrack, setMusicTrack] = useState<string>(timeline?.music.track_id || "hype_beat");
  const [sfxEnabled, setSfxEnabled] = useState<boolean>(timeline ? timeline.sfx_cues.length > 0 : true);
  const [beatSync, setBeatSync] = useState<boolean>(timeline?.music.beat_sync || false);
  const [parallax25d, setParallax25d] = useState<boolean>(timeline?.parallax_25d || false);
  const [endCardText, setEndCardText] = useState<string>(timeline?.end_card_text || "Follow for Part 2!");
  const [burnCaptions, setBurnCaptions] = useState<boolean>(
    timeline?.caption_config.style !== "none" && job.settings.burn_captions !== false
  );

  const [capCfg, setCapCfg] = useState<Studio3CaptionRenderConfig>(
    timeline?.caption_config || {
      style: "tiktok_pop",
      font_name: "Arial Black",
      font_size: 56,
      primary_color: "#FFFFFF",
      highlight_color: "#C1FB79",
      outline_color: "#000000",
      outline_width: 4,
      shadow: 2,
      position: "bottom_safe",
      emojis: false,
      uppercase: false,
      keyword_emphasis: true,
      character_colors: {},
    }
  );

  const [hookAbIndices, setHookAbIndices] = useState<number[]>([]);
  const [attrConfirmed, setAttrConfirmed] = useState<boolean>(false);
  const [customPackName, setCustomPackName] = useState<string>("");
  const [coverTitle, setCoverTitle] = useState<string>("");
  const [buildingTl, setBuildingTl] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [genCover, setGenCover] = useState(false);
  const [genPost, setGenPost] = useState(false);

  // Extras: Series continuity + chapter splitter + performance logger
  const [continuity, setContinuity] = useState<{
    series_slug: string;
    suggested_part_number: number;
    total_episodes: number;
    previously_on_line: string;
  } | null>(null);
  const [views, setViews] = useState(0);
  const [avgWatchSec, setAvgWatchSec] = useState(0);
  const [retPct, setRetPct] = useState(0);
  const [loggingPerf, setLoggingPerf] = useState(false);

  useEffect(() => {
    api
      .getStudio3PresetPacks()
      .then((res) => {
        setPacks(res.packs || []);
        setMusicTracks(res.music_tracks || []);
        if (res.color_looks?.length) setColorLooks(res.color_looks);
      })
      .catch(() => {});
    api
      .getStudio3SeriesContinuity(job.job_id)
      .then(setContinuity)
      .catch(() => {});
  }, [job.job_id]);

  useEffect(() => {
    if (!timeline) return;
    setPackId(timeline.preset_pack_id);
    setAspectRatio(timeline.aspect_ratio);
    setFps(timeline.fps);
    setColorLook(timeline.color_look);
    setMusicTrack(timeline.music.track_id);
    setBeatSync(timeline.music.beat_sync);
    setParallax25d(timeline.parallax_25d);
    setEndCardText(timeline.end_card_text);
    setCapCfg(timeline.caption_config);
    setBurnCaptions(timeline.caption_config.style !== "none" && job.settings.burn_captions !== false);
  }, [timeline, job.settings.burn_captions]);

  const applyPackPreset = (pid: string) => {
    setPackId(pid);
    const pk = packs.find((p) => p.id === pid);
    if (!pk) return;
    setColorLook(pk.color_look);
    setMusicTrack(pk.music_mood);
    setSfxEnabled(pk.sfx_enabled);
    setBeatSync(pk.beat_sync);
    setCapCfg((prev) => ({
      ...prev,
      style: pk.caption_style,
      position: pk.caption_position,
      highlight_color: pk.highlight_color,
    }));
  };

  const handleBuildTimeline = async () => {
    setBuildingTl(true);
    try {
      const res = await api.buildStudio3Timeline(job.job_id, {
        preset_pack_id: packId,
        aspect_ratio: aspectRatio,
        fps,
        color_look: colorLook,
        music_track: musicTrack,
        sfx_enabled: sfxEnabled,
        beat_sync: beatSync,
        parallax_25d: parallax25d,
        end_card_text: endCardText,
        caption_config: capCfg,
      });
      onTimelineChange(res.timeline, res.retention_warnings || []);
      if (res.job) onJobUpdate(res.job);
      toast.success(`Compiled ${res.timeline.clips.length} timed cuts (${res.timeline.duration.toFixed(1)}s)`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not build timeline");
    } finally {
      setBuildingTl(false);
    }
  };

  const handleRender = async (previewMode: boolean) => {
    if (!previewMode && !attrConfirmed) {
      toast.error("Please confirm the source permission & attribution checkbox first.");
      return;
    }
    setRendering(true);
    try {
      const effectiveCapCfg = burnCaptions
        ? capCfg
        : { ...capCfg, style: "none" as Studio3CaptionStyleMode };
      // Save latest timeline choices right before rendering
      await api.buildStudio3Timeline(job.job_id, {
        preset_pack_id: packId,
        aspect_ratio: aspectRatio,
        fps,
        color_look: colorLook,
        music_track: musicTrack,
        sfx_enabled: sfxEnabled,
        beat_sync: beatSync,
        parallax_25d: parallax25d,
        end_card_text: endCardText,
        caption_config: effectiveCapCfg,
      });
      const updated = await api.renderStudio3Video(job.job_id, {
        preview_mode: previewMode,
        preset_pack_id: packId,
        aspect_ratio: aspectRatio,
        fps,
        color_look: colorLook,
        parallax_25d: parallax25d,
        end_card_text: endCardText,
        attribution_confirmed: true,
        hook_variant_indices: previewMode ? [] : hookAbIndices,
        generate_cover: true,
        generate_post_pack: true,
        burn_captions: burnCaptions && capCfg.style !== "none",
      });
      onJobUpdate(updated);
      toast.success(previewMode ? "Rendering fast low-res preview..." : "Rendering full 1080p GPU MP4...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start render");
    } finally {
      setRendering(false);
    }
  };

  const handleSaveCustomPack = async () => {
    const nm = customPackName.trim();
    if (!nm) {
      toast.error("Enter a name for your custom preset pack.");
      return;
    }
    const base = packs.find((p) => p.id === packId);
    try {
      const res = await api.saveStudio3PresetPack({
        id: nm.toLowerCase().replace(/[^a-z0-9]+/g, "_"),
        name: nm,
        description: `Custom Studio 3 pack (${capCfg.style}, ${colorLook})`,
        is_custom: true,
        caption_style: capCfg.style,
        caption_position: capCfg.position,
        highlight_color: capCfg.highlight_color,
        motion_palette: base?.motion_palette || ["ken_burns", "zoom_in", "punch_zoom"],
        transition_palette: base?.transition_palette || ["cut", "whip_pan", "flash"],
        vfx_overlays: base?.vfx_overlays || ["vignette"],
        color_look: colorLook,
        music_mood: musicTrack,
        music_volume: 0.16,
        sfx_enabled: sfxEnabled,
        beat_sync: beatSync,
      });
      setPacks((prev) => [...prev.filter((x) => x.id !== res.pack.id), res.pack]);
      setPackId(res.pack.id);
      setCustomPackName("");
      toast.success(`Saved preset pack "${res.pack.name}"`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not save preset pack");
    }
  };

  const handleUploadBgm = async (file: File) => {
    try {
      await api.uploadStudio3CustomMusic(job.job_id, file);
      setMusicTrack("custom");
      toast.success(`Loaded custom music: ${file.name}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Music upload failed");
    }
  };

  const handleMakeCover = async () => {
    setGenCover(true);
    try {
      await api.generateStudio3Cover(job.job_id, {
        panel_id: selectedPanelId,
        title_text: coverTitle,
      });
      const latest = await api.getStudio3Job(job.job_id);
      onJobUpdate(latest);
      toast.success("Cover poster regenerated from selected panel");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Cover failed");
    } finally {
      setGenCover(false);
    }
  };

  const handleGenPostPack = async () => {
    setGenPost(true);
    try {
      await api.generateStudio3PostPack(job.job_id);
      const latest = await api.getStudio3Job(job.job_id);
      onJobUpdate(latest);
      toast.success("Generated titles, description, hashtags & post.txt");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Post pack failed");
    } finally {
      setGenPost(false);
    }
  };

  const handleLogPerformance = async () => {
    setLoggingPerf(true);
    try {
      await api.addStudio3PerformanceEntry({
        job_id: job.job_id,
        title: job.source_attribution.title || job.name,
        preset: job.settings.preset,
        preset_pack_id: packId,
        hook_text: script?.lines[0]?.text || "",
        views,
        avg_watch_sec: avgWatchSec,
        retention_pct: retPct,
        likes: 0,
      });
      toast.success("Logged video stats to Studio 3 Hub analytics");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not save metrics");
    } finally {
      setLoggingPerf(false);
    }
  };

  const out = job.render_outputs;
  const activeVideoPath = out?.final_mp4 || out?.preview_mp4 || null;
  const activeVideoUrl = activeVideoPath
    ? api.getStudio3OutputUrl(job.job_id, activeVideoPath, out?.rendered_at || "")
    : null;
  const coverUrl = out?.cover_path
    ? api.getStudio3OutputUrl(job.job_id, out.cover_path, String(Date.now()))
    : null;

  return (
    <div className="space-y-4 text-xs">
      {/* 1. Preset Packs & Effects Controls */}
      <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="font-bold text-cf-text flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-cf-accent" />
            Preset Packs &amp; Visual Effects
          </span>
          {continuity && (
            <span className="text-[10px] font-mono text-cf-dim">
              Part {continuity.suggested_part_number}/{continuity.total_episodes}
            </span>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Style Preset Pack</label>
            <select
              value={packId}
              onChange={(e) => applyPackPreset(e.target.value)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {packs.map((pk) => (
                <option key={pk.id} value={pk.id}>
                  {pk.name} {pk.is_custom ? "(Custom)" : ""}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Color Grade</label>
            <select
              value={colorLook}
              onChange={(e) => setColorLook(e.target.value)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {colorLooks.map((lk) => (
                <option key={lk} value={lk}>
                  {lk}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Aspect Ratio</label>
            <select
              value={aspectRatio}
              onChange={(e) => setAspectRatio(e.target.value as Studio3AspectRatio)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              <option value="9:16">9:16 Vertical (1080×1920)</option>
              <option value="1:1">1:1 Square (1080×1080)</option>
              <option value="16:9">16:9 Landscape (1920×1080)</option>
            </select>
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Frame Rate</label>
            <select
              value={fps}
              onChange={(e) => setFps(Number(e.target.value))}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              <option value={30}>30 fps (Recommended)</option>
              <option value={60}>60 fps Smooth</option>
            </select>
          </div>
        </div>

        {/* Save Custom Preset Pack */}
        <div className="flex gap-1.5 pt-0.5">
          <input
            type="text"
            value={customPackName}
            onChange={(e) => setCustomPackName(e.target.value)}
            placeholder="Save current setup as new pack..."
            className="cf-input py-1 text-[11px] flex-1"
          />
          <Button size="sm" variant="secondary" onClick={handleSaveCustomPack}>
            <Plus className="w-3 h-3" /> Save Pack
          </Button>
        </div>
      </div>

      {/* 2. Captions Styling (All Studio Presets + Font, Size & Colors) */}
      <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="font-bold text-cf-text">Captions, Designs, Sizes &amp; Colors</div>
          <label className="flex items-center gap-1.5 text-[11px] font-mono text-cf-accent cursor-pointer">
            <input
              type="checkbox"
              checked={burnCaptions && capCfg.style !== "none"}
              onChange={(e) => {
                const on = e.target.checked;
                setBurnCaptions(on);
                if (!on) {
                  setCapCfg({ ...capCfg, style: "none" });
                } else if (capCfg.style === "none") {
                  setCapCfg({ ...capCfg, style: "tiktok_pop" });
                }
              }}
              className="accent-[#c1fb79]"
            />
            <span>{burnCaptions && capCfg.style !== "none" ? "Captions ON" : "No Captions (OFF)"}</span>
          </label>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Style / Design Preset</label>
            <select
              value={burnCaptions ? capCfg.style : "none"}
              onChange={(e) => {
                const styleId = e.target.value as Studio3CaptionStyleMode;
                setBurnCaptions(styleId !== "none");
                const preset = CAPTION_STYLES.find((s) => s.id === styleId);
                if (preset) {
                  setCapCfg({
                    ...capCfg,
                    style: styleId,
                    font_name: preset.font_name,
                    font_size: preset.font_size,
                    primary_color: preset.primary_color,
                    highlight_color: preset.highlight_color,
                    outline_color: preset.outline_color,
                    outline_width: preset.outline_width,
                    shadow: preset.shadow,
                    uppercase: preset.uppercase,
                    emojis: preset.emojis,
                  });
                } else {
                  setCapCfg({ ...capCfg, style: styleId });
                }
              }}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              <option value="none">No Captions (Fast · Skip Burn)</option>
              {CAPTION_STYLES.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Font Family</label>
            <select
              value={capCfg.font_name}
              onChange={(e) => setCapCfg({ ...capCfg, font_name: e.target.value })}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {CAPTION_FONTS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Safe Zone Position</label>
            <select
              value={capCfg.position}
              onChange={(e) =>
                setCapCfg({ ...capCfg, position: e.target.value as "bottom_safe" | "middle" | "top_safe" })
              }
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              <option value="bottom_safe">Bottom Safe (Above Shorts UI)</option>
              <option value="middle">Center Screen</option>
              <option value="top_safe">Top Safe Margin</option>
            </select>
          </div>
          <div>
            <div className="flex justify-between text-[10px] font-mono text-cf-dim">
              <span>Font Size</span>
              <span>{capCfg.font_size}px</span>
            </div>
            <input
              type="range"
              min={24}
              max={110}
              step={2}
              value={capCfg.font_size}
              onChange={(e) => setCapCfg({ ...capCfg, font_size: Number(e.target.value) })}
              className="w-full accent-[#c1fb79] mt-2"
            />
          </div>
        </div>

        <AndroidCaptionPreview
          sampleText={
            script?.lines?.[0]?.text ||
            (job.settings.language === "hi"
              ? "आगे जो हुआ किसी ने नहीं सोचा"
              : "Watch what happens next")
          }
          fontName={capCfg.font_name}
          fontSizePx={capCfg.font_size}
          position={capCfg.position}
          primaryColor={capCfg.primary_color}
          highlightColor={capCfg.highlight_color}
          outlineColor={capCfg.outline_color}
          outlineWidth={capCfg.outline_width}
          uppercase={capCfg.uppercase}
          backgroundUrl={
            job.panels?.[0]
              ? api.getStudio3PanelImageUrl(
                  job.job_id,
                  job.panels[0].id,
                  "original",
                  420,
                  job.panels[0].sha256?.slice(0, 6) || ""
                )
              : null
          }
        />

        <div className="grid grid-cols-3 gap-2 items-center">
          <label className="flex items-center justify-between gap-1 text-[10px] font-mono text-cf-dim bg-cf-surface/60 px-2 py-1 rounded-lg border border-cf-border">
            <span>Text</span>
            <input
              type="color"
              value={capCfg.primary_color}
              onChange={(e) => setCapCfg({ ...capCfg, primary_color: e.target.value })}
              className="w-6 h-5 rounded border border-cf-border bg-transparent cursor-pointer"
            />
          </label>
          <label className="flex items-center justify-between gap-1 text-[10px] font-mono text-cf-dim bg-cf-surface/60 px-2 py-1 rounded-lg border border-cf-border">
            <span>Highlight</span>
            <input
              type="color"
              value={capCfg.highlight_color}
              onChange={(e) => setCapCfg({ ...capCfg, highlight_color: e.target.value })}
              className="w-6 h-5 rounded border border-cf-border bg-transparent cursor-pointer"
            />
          </label>
          <label className="flex items-center justify-between gap-1 text-[10px] font-mono text-cf-dim bg-cf-surface/60 px-2 py-1 rounded-lg border border-cf-border">
            <span>Outline</span>
            <input
              type="color"
              value={capCfg.outline_color}
              onChange={(e) => setCapCfg({ ...capCfg, outline_color: e.target.value })}
              className="w-6 h-5 rounded border border-cf-border bg-transparent cursor-pointer"
            />
          </label>
        </div>

        <div className="grid grid-cols-2 gap-2 items-center">
          <div>
            <div className="flex justify-between text-[10px] font-mono text-cf-dim">
              <span>Outline Width</span>
              <span>{capCfg.outline_width}</span>
            </div>
            <input
              type="range"
              min={0}
              max={10}
              value={capCfg.outline_width}
              onChange={(e) => setCapCfg({ ...capCfg, outline_width: Number(e.target.value) })}
              className="w-full accent-[#c1fb79]"
            />
          </div>
          <div>
            <div className="flex justify-between text-[10px] font-mono text-cf-dim">
              <span>Drop Shadow</span>
              <span>{capCfg.shadow}</span>
            </div>
            <input
              type="range"
              min={0}
              max={6}
              step={0.5}
              value={capCfg.shadow}
              onChange={(e) => setCapCfg({ ...capCfg, shadow: Number(e.target.value) })}
              className="w-full accent-[#c1fb79]"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-3 text-[11px]">
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={capCfg.keyword_emphasis}
              onChange={(e) => setCapCfg({ ...capCfg, keyword_emphasis: e.target.checked })}
              className="accent-[#c1fb79]"
            />
            Keyword Glow
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={capCfg.uppercase}
              onChange={(e) => setCapCfg({ ...capCfg, uppercase: e.target.checked })}
              className="accent-[#c1fb79]"
            />
            UPPERCASE
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={capCfg.emojis}
              onChange={(e) => setCapCfg({ ...capCfg, emojis: e.target.checked })}
              className="accent-[#c1fb79]"
            />
            Emojis
          </label>
        </div>

        {/* Live Style Preview */}
        <div className="rounded-lg bg-black/80 border border-cf-border/80 py-2 px-3 text-center overflow-hidden">
          <span
            className="inline-block px-2 py-0.5 rounded font-extrabold tracking-wide leading-tight"
            style={{
              fontFamily: capCfg.font_name,
              fontSize: `${Math.max(13, Math.min(24, Math.round(capCfg.font_size * 0.34)))}px`,
              fontStyle: capCfg.style === "serif_editorial" ? "italic" : "normal",
              color: capCfg.primary_color,
              backgroundColor:
                capCfg.style === "hormozi_pill" || capCfg.style === "glass_box"
                  ? "rgba(18, 20, 20, 0.82)"
                  : "transparent",
              textShadow: `0 0 ${Math.max(1, capCfg.outline_width)}px ${capCfg.outline_color}, 0 ${capCfg.shadow}px ${Math.max(2, capCfg.shadow * 2)}px rgba(0,0,0,0.85)`,
            }}
          >
            {capCfg.uppercase ? "WATCH THIS " : "Watch this "}
            <span style={{ color: capCfg.highlight_color }}>
              {capCfg.uppercase ? "INSANE" : "insane"}
            </span>
            {capCfg.uppercase ? " TWIST" : " twist"}
            {capCfg.emojis ? " 🔥" : ""}
          </span>
        </div>
      </div>

      {/* 3. Music, SFX, 2.5D Parallax & End Card */}
      <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="font-bold text-cf-text flex items-center gap-1.5">
            <Music className="w-3.5 h-3.5 text-cf-accent" />
            Audio Mix (-14 LUFS) &amp; Motion
          </span>
          <button
            type="button"
            onClick={() => bgmInputRef.current?.click()}
            className="text-[11px] font-mono text-cf-accent hover:underline inline-flex items-center gap-1"
          >
            <Upload className="w-3 h-3" /> Upload BGM
          </button>
          <input
            ref={bgmInputRef}
            type="file"
            accept="audio/*"
            className="hidden"
            onChange={(e) => e.target.files?.[0] && handleUploadBgm(e.target.files[0])}
          />
        </div>

        <select
          value={musicTrack}
          onChange={(e) => setMusicTrack(e.target.value)}
          className="cf-input py-1.5 text-xs"
        >
          <option value="auto_by_mood">Auto Mood Music (Auto-Ducked)</option>
          {musicTracks.map((mt) => (
            <option key={mt.id} value={mt.id}>
              {mt.name} ({mt.bpm} BPM · CC0 Offline)
            </option>
          ))}
          <option value="custom">Custom Uploaded Track</option>
          <option value="none">No Background Music</option>
        </select>

        <div className="flex flex-wrap gap-3 text-[11px]">
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={sfxEnabled}
              onChange={(e) => setSfxEnabled(e.target.checked)}
              className="accent-[#c1fb79]"
            />
            Emotion SFX
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={beatSync}
              onChange={(e) => setBeatSync(e.target.checked)}
              className="accent-[#c1fb79]"
            />
            Beat-Sync Cuts
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input
              type="checkbox"
              checked={parallax25d}
              onChange={(e) => setParallax25d(e.target.checked)}
              className="accent-[#c1fb79]"
            />
            2.5D Depth Zoom
          </label>
        </div>

        <input
          type="text"
          value={endCardText}
          onChange={(e) => setEndCardText(e.target.value)}
          placeholder="End card text (e.g. Follow for Part 2!)"
          className="cf-input py-1.5 text-xs"
        />

        {script && script.hook_options.length > 1 && (
          <div className="pt-1 space-y-1">
            <div className="text-[10px] font-mono text-cf-dim">
              Hook A/B Export (Optional — also render alternate openings):
            </div>
            <div className="flex flex-wrap gap-1.5">
              {script.hook_options.map((hk, idx) =>
                idx === script.selected_hook_index ? null : (
                  <label
                    key={idx}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cf-surface border border-cf-border text-[10px] cursor-pointer"
                    title={hk}
                  >
                    <input
                      type="checkbox"
                      checked={hookAbIndices.includes(idx)}
                      onChange={(e) =>
                        setHookAbIndices((prev) =>
                          e.target.checked ? [...prev, idx] : prev.filter((x) => x !== idx)
                        )
                      }
                      className="accent-[#c1fb79]"
                    />
                    Hook #{idx + 1}
                  </label>
                )
              )}
            </div>
          </div>
        )}
      </div>

      {/* 4. Retention Warnings (Advice Only) */}
      {warnings.length > 0 && (
        <div className="p-2.5 rounded-xl bg-amber-950/20 border border-amber-500/35 space-y-1.5">
          <div className="text-[11px] font-bold text-amber-300 flex items-center gap-1.5">
            <Info className="w-3.5 h-3.5" />
            Retention Check (Advice Only)
          </div>
          {warnings.slice(0, 4).map((w, i) => (
            <div key={i} className="text-[11px] text-amber-100/85 flex gap-1.5">
              <AlertTriangle className="w-3 h-3 text-amber-400 shrink-0 mt-0.5" />
              <span>{w.message}</span>
            </div>
          ))}
        </div>
      )}

      {/* 5. Build Timeline & Render Actions */}
      <div
        id="studio3-export-actions"
        className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5 transition-all duration-300"
      >
        <label className="flex items-start gap-2 text-[11px] text-cf-muted cursor-pointer leading-snug">
          <input
            type="checkbox"
            checked={attrConfirmed}
            onChange={(e) => setAttrConfirmed(e.target.checked)}
            className="mt-0.5 accent-[#c1fb79]"
          />
          <span>
            I confirm I have permission to adapt this source material (crediting source alone does not grant copyright permission).
          </span>
        </label>

        <div className="grid grid-cols-2 gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={buildingTl || busy || !script}
            onClick={handleBuildTimeline}
          >
            {buildingTl ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            Build Timeline
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={rendering || busy || !script}
            onClick={() => handleRender(true)}
          >
            <Play className="w-3.5 h-3.5" />
            Fast Preview
          </Button>
        </div>

        <Button
          size="sm"
          disabled={rendering || busy || !script || !attrConfirmed}
          onClick={() => handleRender(false)}
          className="w-full"
        >
          {rendering ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Film className="w-3.5 h-3.5" />}
          Export Final {aspectRatio} MP4 (GPU / -14 LUFS)
        </Button>
      </div>

      {/* 6. Rendered Video, SendToPhone, Cover & Post Pack */}
      {out && activeVideoUrl && (
        <div className="p-3 rounded-xl bg-cf-moss/20 border border-cf-accent/40 space-y-3">
          <div className="flex items-center justify-between">
            <span className="font-bold text-cf-accent flex items-center gap-1.5">
              <CheckCircle2 className="w-4 h-4" />
              {out.final_mp4 ? "Final MP4 Ready" : "Fast Preview Ready"}
            </span>
            <span className="text-[10px] font-mono text-cf-text">
              {out.width}×{out.height} · {out.fps}fps · {out.encoder}
            </span>
          </div>

          <TunnelVideo
            controls
            playsInline
            src={activeVideoUrl}
            className="w-full max-h-[320px] rounded-xl bg-black border border-cf-border"
          />

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <SmartDownloadButton
              sourceUrl={activeVideoUrl}
              fileName={`${job.name.replace(/[^a-zA-Z0-9_-]+/g, "_")}.mp4`}
              studio="studio3"
              label="Download MP4"
              title="Save into ClipCat Clips/Studio 3/"
              className="inline-flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl bg-cf-deep border border-cf-border text-xs font-medium text-cf-text hover:border-cf-accent/50 cursor-pointer disabled:opacity-50"
            />
            <Button size="sm" onClick={() => onOpenSendToPhone(activeVideoUrl)}>
              <Smartphone className="w-3.5 h-3.5" />
              Send to Phone
            </Button>
            {onOpenYouTube && (
              <Button size="sm" variant="secondary" onClick={() => onOpenYouTube(activeVideoUrl)}>
                <Youtube className="w-3.5 h-3.5 text-red-400" />
                YouTube
              </Button>
            )}
          </div>

          {out.hook_variants.length > 0 && (
            <div className="space-y-1 pt-1 border-t border-cf-border/60">
              <div className="text-[10px] font-mono text-cf-dim">Hook A/B Variants:</div>
              {out.hook_variants.map((hv) => (
                <button
                  key={hv.hook_index}
                  type="button"
                  onClick={async () => {
                    try {
                      const url = api.getStudio3OutputUrl(job.job_id, hv.mp4_path);
                      const blob = await fetchTunnelBlob(url, { cache: "no-store", expectPrefix: "video/" });
                      const obj = URL.createObjectURL(blob);
                      const a = document.createElement("a");
                      a.href = obj;
                      a.download = `hook_${hv.hook_index + 1}.mp4`;
                      document.body.appendChild(a);
                      a.click();
                      a.remove();
                      window.setTimeout(() => URL.revokeObjectURL(obj), 2500);
                    } catch (err) {
                      toast.error(err instanceof Error ? err.message : "Could not download hook variant");
                    }
                  }}
                  className="block w-full text-left text-[11px] font-mono text-cf-accent hover:underline truncate cursor-pointer"
                >
                  ↓ Download Hook #{hv.hook_index + 1}: {hv.hook_text}
                </button>
              ))}
            </div>
          )}

          {/* Cover & Post Pack */}
          <div className="space-y-2 pt-2 border-t border-cf-border/60">
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={coverTitle}
                onChange={(e) => setCoverTitle(e.target.value)}
                placeholder="Cover title override..."
                className="cf-input py-1 text-[11px] flex-1"
              />
              <Button size="sm" variant="secondary" disabled={genCover} onClick={handleMakeCover}>
                <ImageIcon className="w-3 h-3" /> Cover
              </Button>
            </div>
            {coverUrl && (
              <div className="flex items-center justify-between gap-2 p-2 rounded-lg bg-cf-deep border border-cf-border">
                <TunnelImage src={coverUrl} alt="Cover" compact eager className="w-9 h-14 object-cover rounded border border-cf-border" />
                <a
                  href={coverUrl}
                  download="cover.jpg"
                  className="text-[11px] font-mono text-cf-accent hover:underline"
                >
                  ↓ Download cover.jpg
                </a>
              </div>
            )}

            <div className="flex items-center justify-between">
              <span className="font-semibold text-cf-text">Post Pack (post.txt)</span>
              <div className="flex gap-1.5">
                <Button size="sm" variant="secondary" disabled={genPost} onClick={handleGenPostPack}>
                  Refresh
                </Button>
                {out.post_pack && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      navigator.clipboard.writeText(out.post_pack?.post_txt || "");
                      toast.success("Copied full post.txt to clipboard");
                    }}
                  >
                    <Copy className="w-3 h-3" /> Copy
                  </Button>
                )}
              </div>
            </div>
            {out.post_pack && (
              <pre className="p-2 rounded-lg bg-cf-deep border border-cf-border text-[10px] font-mono text-cf-muted whitespace-pre-wrap max-h-36 overflow-y-auto">
                {out.post_pack.post_txt}
              </pre>
            )}
          </div>

          {/* Performance Log Quick Entry */}
          <details className="p-2 rounded-lg bg-cf-deep/80 border border-cf-border">
            <summary className="cursor-pointer text-[11px] font-medium text-cf-text flex items-center gap-1.5">
              <BarChart3 className="w-3.5 h-3.5 text-cf-accent" />
              Log Views &amp; Watch Time (Performance Tracker)
            </summary>
            <div className="grid grid-cols-3 gap-1.5 pt-2">
              <input
                type="number"
                min={0}
                value={views}
                onChange={(e) => setViews(Number(e.target.value) || 0)}
                placeholder="Views"
                className="cf-input py-1 text-[11px]"
              />
              <input
                type="number"
                min={0}
                step={0.5}
                value={avgWatchSec}
                onChange={(e) => setAvgWatchSec(Number(e.target.value) || 0)}
                placeholder="Avg Watch s"
                className="cf-input py-1 text-[11px]"
              />
              <input
                type="number"
                min={0}
                max={100}
                value={retPct}
                onChange={(e) => setRetPct(Number(e.target.value) || 0)}
                placeholder="Ret %"
                className="cf-input py-1 text-[11px]"
              />
            </div>
            <Button size="sm" variant="secondary" disabled={loggingPerf} onClick={handleLogPerformance} className="w-full mt-2">
              <Save className="w-3 h-3" /> Save Stats
            </Button>
          </details>
        </div>
      )}
    </div>
  );
}
