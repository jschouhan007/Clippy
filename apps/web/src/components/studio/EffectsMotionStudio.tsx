"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Sparkles,
  Search,
  Star,
  Undo2,
  Redo2,
  Plus,
  Trash2,
  Save,
  Play,
  Pause,
  Wand2,
  Activity,
  Sliders,
  Layers,
  Film,
  Loader2,
  CheckCircle2,
  AlertTriangle,
  Eye,
  KeyRound,
  Music2,
  Magnet,
  Copy,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { TunnelVideo } from "@/components/ui/TunnelMedia";
import { computeLivePreviewTransform } from "@/lib/keyframeEval";
import {
  CandidateClip,
  ClipTimelinePlan,
  ContentProfileSpec,
  EasingType,
  EffectCategory,
  EffectDefinition,
  KeyframeTrack,
  RetentionDiagnostics,
  TimelineEffectEvent,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useStudio } from "@/components/providers/StudioProvider";

const CATEGORY_LABELS: { id: "all" | EffectCategory; label: string }[] = [
  { id: "all", label: "All Effects" },
  { id: "transitions", label: "Transitions" },
  { id: "text_captions", label: "Text & Captions" },
  { id: "camera_motion", label: "Camera & Motion" },
  { id: "speed_time", label: "Speed & Time" },
  { id: "visual_fx", label: "Visual FX" },
  { id: "color_grade", label: "Color Grade" },
  { id: "motion_graphics", label: "Motion Graphics" },
  { id: "masks", label: "Masks & Reveals" },
  { id: "social_engagement", label: "Social & Hooks" },
  { id: "audio_reactive", label: "Audio-Reactive" },
];

const EASING_OPTIONS: EasingType[] = [
  "ease_in_out",
  "linear",
  "ease_in",
  "ease_out",
  "smooth",
  "hold",
  "cubic_bezier",
];

const KEYFRAME_PROPS = [
  { id: "crop_zoom", label: "Zoom (1.0–2.0)", def: 1.12 },
  { id: "rotation", label: "Rotation (deg)", def: 3.0 },
  { id: "brightness", label: "Brightness (-0.3..0.3)", def: 0.08 },
  { id: "contrast", label: "Contrast (0.7..1.6)", def: 1.15 },
  { id: "saturation", label: "Saturation (0..2)", def: 1.25 },
];

interface EffectsMotionStudioProps {
  projectId: string;
  clips: CandidateClip[];
  activeClipId: string | null;
  onSelectClip: (clipId: string) => void;
  platform: string;
  captionStyle: string;
  captionFontSize: number | null;
  onRenderClip: (clipId: string) => void;
  onProfileApplied?: (profileId: string) => void;
}

export function EffectsMotionStudio({
  projectId,
  clips,
  activeClipId,
  onSelectClip,
  platform,
  captionStyle,
  captionFontSize,
  onRenderClip,
  onProfileApplied,
}: EffectsMotionStudioProps) {
  const { toast } = useStudio();
  const clip = useMemo(
    () => clips.find((c) => c.id === activeClipId) || clips[0] || null,
    [clips, activeClipId]
  );

  // Catalog & profiles
  const [catalog, setCatalog] = useState<EffectDefinition[]>([]);
  const [profiles, setProfiles] = useState<ContentProfileSpec[]>([]);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<"all" | EffectCategory>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [aiOnlyFilter, setAiOnlyFilter] = useState(false);
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [selectedDefId, setSelectedDefId] = useState<string>("cam_smart_zoom");

  // Active Timeline & Retention State + Undo/Redo stacks
  const [plan, setPlan] = useState<ClipTimelinePlan | null>(null);
  const [retention, setRetention] = useState<RetentionDiagnostics | null>(null);
  const [undoStack, setUndoStack] = useState<ClipTimelinePlan[]>([]);
  const [redoStack, setRedoStack] = useState<ClipTimelinePlan[]>([]);
  const [loadingPlan, setLoadingPlan] = useState(false);
  const [saving, setSaving] = useState(false);
  const [aiRunning, setAiRunning] = useState(false);
  const [detectingBeats, setDetectingBeats] = useState(false);

  // Add-effect parameter form state
  const [paramValues, setParamValues] = useState<Record<string, unknown>>({});
  const [addStart, setAddStart] = useState<number>(0);
  const [addDuration, setAddDuration] = useState<number>(2.0);
  const [addDirection, setAddDirection] = useState<string>("left");

  // Preview Player state (Live CSS/Canvas vs Server 480p Before/After)
  const previewVideoRef = useRef<HTMLVideoElement | null>(null);
  const [clipTime, setClipTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [previewMode, setPreviewMode] = useState<"live_after" | "live_before" | "server_after" | "server_before">("live_after");
  const [serverPreviewUrls, setServerPreviewUrls] = useState<{ before?: string; after?: string }>({});
  const [renderingExact, setRenderingExact] = useState(false);

  // Keyframe inspector state
  const [activeKfProp, setActiveKfProp] = useState("crop_zoom");
  const [activeKfEasing, setActiveKfEasing] = useState<EasingType>("ease_in_out");
  const [activeKfValue, setActiveKfValue] = useState(1.15);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("clipcat_favorite_effects");
      if (raw) setFavorites(JSON.parse(raw));
    } catch {
      // ignore localStorage failures
    }
    setCatalogError(null);
    Promise.all([api.getEffectsLibrary(), api.getEditingProfiles()])
      .then(([fxList, profList]) => {
        setCatalog(fxList);
        setProfiles(profList);
      })
      .catch((err) => {
        const msg = err instanceof Error ? err.message : "Failed to load effects catalog";
        setCatalogError(msg);
        toast.error(msg);
      });
  }, []);

  useEffect(() => {
    if (!clip) return;
    setLoadingPlan(true);
    setUndoStack([]);
    setRedoStack([]);
    setServerPreviewUrls({});
    setClipTime(0);
    api
      .getClipEditPlan(projectId, clip.id)
      .then((res) => {
        setPlan(res.plan);
        setRetention(res.retention);
      })
      .catch((err) => {
        toast.error(err instanceof Error ? err.message : "Failed to load clip edit plan");
      })
      .finally(() => setLoadingPlan(false));
  }, [projectId, clip?.id]);

  // Reset default parameter controls whenever user picks a different catalog item
  const selectedDef = useMemo(
    () => catalog.find((e) => e.id === selectedDefId) || catalog[0] || null,
    [catalog, selectedDefId]
  );
  useEffect(() => {
    if (!selectedDef || !clip) return;
    const defaults: Record<string, unknown> = {};
    for (const p of selectedDef.parameters) {
      defaults[p.name] = p.default;
    }
    setParamValues(defaults);
    if (selectedDef.category === "color_grade") {
      // Whole-clip color grades cover the entire clip cleanly by default
      setAddStart(0);
      setAddDuration(Number(Math.max(selectedDef.min_duration, Math.min(selectedDef.max_duration, clip.duration)).toFixed(2)));
    } else {
      setAddDuration(selectedDef.default_duration);
      setAddStart(Math.max(0, Number(clipTime.toFixed(2))));
    }
  }, [selectedDef?.id, clip?.id]);

  // Sync proxy preview playback window strictly to [clip.start, clip.end]
  useEffect(() => {
    const vid = previewVideoRef.current;
    if (!vid || !clip || previewMode.startsWith("server_")) return;
    const onTime = () => {
      const rel = Math.max(0, vid.currentTime - clip.start);
      setClipTime(rel);
      if (vid.currentTime >= clip.end) {
        vid.currentTime = clip.start;
        if (!vid.paused) vid.play().catch(() => {});
      }
    };
    vid.addEventListener("timeupdate", onTime);
    return () => vid.removeEventListener("timeupdate", onTime);
  }, [clip?.id, previewMode]);

  const mutatePlan = (updater: (cur: ClipTimelinePlan) => ClipTimelinePlan) => {
    if (!plan) return;
    setUndoStack((prev) => [...prev.slice(-19), plan]);
    setRedoStack([]);
    setPlan(updater(plan));
  };

  const handleUndo = () => {
    if (!plan || undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s, plan]);
    setPlan(prev);
  };

  const handleRedo = () => {
    if (!plan || redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s, plan]);
    setPlan(next);
  };

  const toggleFavorite = (id: string) => {
    setFavorites((prev) => {
      const next = prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id];
      try {
        localStorage.setItem("clipcat_favorite_effects", JSON.stringify(next));
      } catch {}
      return next;
    });
  };

  const filteredCatalog = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return catalog.filter((item) => {
      if (selectedCategory !== "all" && item.category !== selectedCategory) return false;
      if (aiOnlyFilter && !item.ai_rules.allow_auto) return false;
      if (favoritesOnly && !favorites.includes(item.id)) return false;
      if (q) {
        const hay = `${item.name} ${item.description} ${item.id} ${item.tags.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [catalog, selectedCategory, searchQuery, aiOnlyFilter, favoritesOnly, favorites]);

  const handleAiAutoDirect = async (overrideProfile?: string) => {
    if (!clip) return;
    setAiRunning(true);
    try {
      const res = await api.aiSuggestClipEffects(projectId, clip.id, {
        profile_id: overrideProfile ?? (plan?.profile_id || undefined),
        save: false,
      });
      if (plan) setUndoStack((prev) => [...prev.slice(-19), plan]);
      setPlan(res.plan);
      setRetention(res.retention);
      onProfileApplied?.(res.plan.profile_id);
      toast.success(`AI Director selected ${res.plan.events.length} contextual effects for '${res.plan.profile_id}'`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "AI Auto-Direct failed");
    } finally {
      setAiRunning(false);
    }
  };

  const handleDetectBeats = async () => {
    if (!clip || !plan) return;
    setDetectingBeats(true);
    try {
      const res = await api.analyzeClipBeats(projectId, clip.id);
      mutatePlan((cur) => ({ ...cur, beat_markers: res.beats, bpm: res.bpm }));
      toast.success(`Detected ${res.beats.length} beats (~${res.bpm} BPM)`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Beat detection failed");
    } finally {
      setDetectingBeats(false);
    }
  };

  const handleAddEffect = () => {
    if (!selectedDef || !clip || !plan) return;
    const dur = Math.max(selectedDef.min_duration, Math.min(selectedDef.max_duration, addDuration));
    const s = Math.max(0, Math.min(clip.duration - 0.1, addStart));
    const e = Math.min(clip.duration, s + dur);
    const intensity = Number(paramValues.intensity ?? 0.65);
    const ev: TimelineEffectEvent = {
      id: `man_${Date.now().toString(36)}`,
      effect_id: selectedDef.id,
      category: selectedDef.category,
      start: Number(s.toFixed(2)),
      end: Number(e.toFixed(2)),
      intensity: Math.max(0.05, Math.min(1.0, intensity)),
      direction: String(paramValues.direction || addDirection || "left"),
      params: { ...paramValues },
      keyframes: [],
      source: "manual",
      reason: `Added manually from ${selectedDef.category}`,
      requires_confirmation: false,
      confirmed: true,
      enabled: true,
    };
    mutatePlan((cur) => ({ ...cur, events: [...cur.events, ev] }));
    toast.success(`Added ${selectedDef.name} (${s.toFixed(1)}s–${e.toFixed(1)}s)`);
  };

  const handleAddKeyframeAtPlayhead = () => {
    if (!plan || !clip) return;
    const t = Number(Math.max(0, Math.min(clip.duration, clipTime)).toFixed(2));
    mutatePlan((cur) => {
      const tracks = [...cur.keyframe_tracks];
      const idx = tracks.findIndex((tr) => tr.property === activeKfProp);
      const newKf = { t, value: Number(activeKfValue), easing: activeKfEasing };
      if (idx === -1) {
        tracks.push({
          id: `kf_${activeKfProp}`,
          property: activeKfProp,
          keyframes: [newKf],
          loop_mode: "none",
          enabled: true,
        });
      } else {
        const filtered = tracks[idx].keyframes.filter((k) => Math.abs(k.t - t) > 0.05);
        tracks[idx] = {
          ...tracks[idx],
          keyframes: [...filtered, newKf].sort((a, b) => a.t - b.t),
        };
      }
      return { ...cur, keyframe_tracks: tracks };
    });
    toast.info(`Keyframe set: ${activeKfProp} = ${activeKfValue} at ${t}s`);
  };

  const handleSnapKeyframesToBeats = () => {
    if (!plan || !plan.beat_markers.length) {
      toast.info("Detect or add beat markers first.");
      return;
    }
    mutatePlan((cur) => ({
      ...cur,
      keyframe_tracks: cur.keyframe_tracks.map((tr) => ({
        ...tr,
        keyframes: tr.keyframes
          .map((kf) => {
            const best = cur.beat_markers.reduce(
              (acc, b) => (Math.abs(b - kf.t) < Math.abs(acc - kf.t) ? b : acc),
              cur.beat_markers[0]
            );
            return Math.abs(best - kf.t) <= 0.2 ? { ...kf, t: best } : kf;
          })
          .sort((a, b) => a.t - b.t),
      })),
    }));
    toast.success("Snapped nearby keyframes to beat markers!");
  };

  const handleSavePlan = async () => {
    if (!plan || !clip) return;
    setSaving(true);
    try {
      const res = await api.saveClipEditPlan(projectId, clip.id, plan);
      setPlan(res.plan);
      toast.success("Effect timeline & keyframes saved for export!");
    } catch (err) {
      if (err instanceof ApiError && err.status === 402) {
        toast.info(err.message);
        return;
      }
      toast.error(err instanceof Error ? err.message : "Failed to save effect plan");
    } finally {
      setSaving(false);
    }
  };

  const handleRenderExactPreview = async (mode: "before" | "after") => {
    if (!clip || !plan) return;
    setRenderingExact(true);
    try {
      const res = await api.renderClipExactPreview(projectId, clip.id, {
        mode,
        platform,
        caption_style: captionStyle,
        burn_captions: captionStyle !== "none",
        caption_font_size: captionFontSize ?? undefined,
        plan: mode === "after" ? plan : undefined,
      });
      setServerPreviewUrls((prev) => ({ ...prev, [mode]: res.video_url }));
      setPreviewMode(mode === "before" ? "server_before" : "server_after");
      toast.success(`Rendered pixel-exact 480p ${mode.toUpperCase()} preview!`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Preview render failed");
    } finally {
      setRenderingExact(false);
    }
  };

  const seekLocal = (relSec: number) => {
    if (!clip) return;
    const clamped = Math.max(0, Math.min(clip.duration, relSec));
    setClipTime(clamped);
    if (previewVideoRef.current && previewMode.startsWith("live_")) {
      previewVideoRef.current.currentTime = clip.start + clamped;
    } else if (previewVideoRef.current) {
      previewVideoRef.current.currentTime = clamped;
    }
  };

  const togglePlay = () => {
    const vid = previewVideoRef.current;
    if (!vid || !clip) return;
    if (vid.paused) {
      if (previewMode.startsWith("live_") && (vid.currentTime < clip.start || vid.currentTime >= clip.end)) {
        vid.currentTime = clip.start;
      }
      vid.play().catch(() => {});
      setIsPlaying(true);
    } else {
      vid.pause();
      setIsPlaying(false);
    }
  };

  if (!clip) {
    return (
      <Card className="p-8 text-center text-sm text-cf-muted">
        Suggest or create a clip first in <strong>Clips &amp; Studio</strong> to edit effects, transitions, and keyframes.
      </Card>
    );
  }

  const liveStyle =
    plan && previewMode === "live_after"
      ? computeLivePreviewTransform(
          clipTime,
          plan.events,
          plan.keyframe_tracks,
          plan.color_look,
          plan.beat_markers
        )
      : { transform: "scale(1)", filter: "none", vignetteOpacity: 0, activeBadges: [], hasProgressBar: false };

  return (
    <div className="space-y-5 cf-animate-enter">
      {/* Top Toolbar: Clip Picker + 15 Content Profile + AI Auto-Direct + Undo/Redo + Save */}
      <Card className="p-4 sm:p-5 flex flex-col xl:flex-row xl:items-center justify-between gap-3 border-cf-accent/30 bg-gradient-to-r from-cf-panel via-cf-panel to-cf-moss/35">
        <div className="flex flex-wrap items-center gap-2.5">
          <div>
            <label className="cf-label">Editing Clip</label>
            <select
              value={clip.id}
              onChange={(e) => onSelectClip(e.target.value)}
              className="cf-select text-xs font-mono min-w-[200px]"
            >
              {clips.map((c, idx) => (
                <option key={c.id} value={c.id}>
                  #{idx + 1} · {c.id} ({c.duration.toFixed(1)}s)
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="cf-label">Content Profile (15 Modes)</label>
            <select
              value={plan?.profile_id || "auto"}
              onChange={(e) => handleAiAutoDirect(e.target.value)}
              className="cf-select text-xs min-w-[190px]"
            >
              <option value="auto">Auto-Detect Best Profile</option>
              {profiles.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>

          <Button
            size="sm"
            variant="secondary"
            onClick={() => handleAiAutoDirect("auto")}
            disabled={aiRunning || loadingPlan}
            className="mt-4"
          >
            {aiRunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5 text-cf-accent" />}
            AI Auto-Direct Clip
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="ghost" onClick={handleUndo} disabled={undoStack.length === 0}>
            <Undo2 className="w-3.5 h-3.5" /> Undo
          </Button>
          <Button size="sm" variant="ghost" onClick={handleRedo} disabled={redoStack.length === 0}>
            <Redo2 className="w-3.5 h-3.5" /> Redo
          </Button>
        </div>
      </Card>

      {/* Retention Diagnostics & Profile Insight */}
      {retention && plan && (
        <Card className="p-4 space-y-2.5 bg-cf-panel/80">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-cf-text flex items-center gap-2">
              <Activity className="w-4 h-4 text-cf-accent" />
              Retention &amp; Pacing Diagnostics
              <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/35">
                {plan.profile_reason || `Profile: ${plan.profile_id}`}
              </span>
            </div>
            <div className="flex flex-wrap gap-2 text-[11px] font-mono">
              <span>Hook: <strong className="text-cf-accent">{Math.round(retention.hook_strength * 100)}%</strong></span>
              <span>Pacing: <strong className="text-cf-accent">{Math.round(retention.pacing_score * 100)}%</strong></span>
              <span>Payoff: <strong className="text-cf-accent">{Math.round(retention.payoff_strength * 100)}%</strong></span>
              <span>Audio Energy: <strong>{Math.round(retention.audio_energy_score * 100)}%</strong></span>
            </div>
          </div>
          {retention.notes.length > 0 && (
            <div className="flex flex-wrap gap-2 text-[11px] text-cf-muted">
              {retention.notes.map((n, i) => (
                <span key={i} className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border">
                  {n}
                </span>
              ))}
            </div>
          )}
        </Card>
      )}

      {loadingPlan || !plan ? (
        <Card className="p-12 flex items-center justify-center">
          <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
        </Card>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
          {/* LEFT 7 COLS: Preview + Timeline + Beat Editor + Keyframe Editor */}
          <div className="xl:col-span-7 space-y-4">
            {/* Before / After Preview Card */}
            <Card className="overflow-hidden p-0">
              <div className="px-4 py-2.5 bg-cf-deep border-b border-cf-border flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="secondary" onClick={togglePlay}>
                    {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                    {isPlaying ? "Pause" : "Play Clip"}
                  </Button>
                  <span className="font-mono text-xs text-cf-muted">
                    {clipTime.toFixed(2)}s / {clip.duration.toFixed(2)}s
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setPreviewMode("live_before")}
                    className={`px-2.5 py-1 rounded-full text-[11px] font-mono border transition-all ${
                      previewMode === "live_before"
                        ? "bg-cf-raised text-cf-text border-cf-accent/45 font-semibold"
                        : "border-cf-border text-cf-dim hover:text-cf-text"
                    }`}
                  >
                    Live Before
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewMode("live_after")}
                    className={`px-2.5 py-1 rounded-full text-[11px] font-mono border transition-all ${
                      previewMode === "live_after"
                        ? "bg-cf-moss text-cf-accent border-cf-accent/45 font-semibold"
                        : "border-cf-border text-cf-dim hover:text-cf-text"
                    }`}
                  >
                    Live After
                  </button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={renderingExact}
                    onClick={() => handleRenderExactPreview("before")}
                  >
                    {renderingExact ? <Loader2 className="w-3 h-3 animate-spin" /> : <Eye className="w-3 h-3" />}
                    480p Before
                  </Button>
                  <Button
                    size="sm"
                    disabled={renderingExact}
                    onClick={() => handleRenderExactPreview("after")}
                  >
                    {renderingExact ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
                    480p Exact After
                  </Button>
                </div>
              </div>

              <div className="relative bg-black flex items-center justify-center overflow-hidden aspect-video max-h-[360px]">
                <TunnelVideo
                  ref={previewVideoRef}
                  src={
                    previewMode === "server_before" && serverPreviewUrls.before
                      ? serverPreviewUrls.before
                      : previewMode === "server_after" && serverPreviewUrls.after
                      ? serverPreviewUrls.after
                      : api.getProxyUrl(projectId)
                  }
                  onLoadedMetadata={() => {
                    if (previewVideoRef.current && previewMode.startsWith("live_")) {
                      previewVideoRef.current.currentTime = clip.start;
                    }
                  }}
                  style={
                    previewMode.startsWith("live_")
                      ? { transform: liveStyle.transform, filter: liveStyle.filter, transition: "transform 60ms linear" }
                      : undefined
                  }
                  className="max-h-[360px] w-auto object-contain"
                  controls={previewMode.startsWith("server_")}
                  playsInline
                />

                {previewMode === "live_after" && liveStyle.vignetteOpacity > 0 && (
                  <div
                    className="pointer-events-none absolute inset-0"
                    style={{
                      background: `radial-gradient(circle, transparent 52%, rgba(0,0,0,${liveStyle.vignetteOpacity}) 100%)`,
                    }}
                  />
                )}

                {previewMode === "live_after" &&
                  liveStyle.activeBadges.map((b) => (
                    <div
                      key={b.id}
                      className="pointer-events-none absolute top-4 left-1/2 -translate-x-1/2 px-3 py-1 rounded-md bg-cf-accent text-cf-accent-ink font-mono text-xs font-extrabold shadow-lg"
                    >
                      {String(b.params?.text || b.effect_id.replace("gfx_", "").replace("soc_", "").toUpperCase())}
                    </div>
                  ))}

                {previewMode === "live_after" && liveStyle.hasProgressBar && (
                  <div
                    className="pointer-events-none absolute bottom-0 left-0 h-1.5 bg-cf-accent"
                    style={{ width: `${Math.min(100, (clipTime / Math.max(0.2, clip.duration)) * 100)}%` }}
                  />
                )}
              </div>

              {/* Scrubber & Beat Bar */}
              <div className="p-3 bg-cf-panel border-t border-cf-border space-y-2">
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    min={0}
                    max={Math.max(0.5, clip.duration)}
                    step={0.05}
                    value={clipTime}
                    onChange={(e) => seekLocal(parseFloat(e.target.value))}
                    className="w-full accent-cf-accent cursor-pointer"
                  />
                </div>

                {/* Beat Detection & Manual Beat Markers */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <div className="flex items-center gap-2 text-xs">
                    <Button size="sm" variant="secondary" onClick={handleDetectBeats} disabled={detectingBeats}>
                      {detectingBeats ? <Loader2 className="w-3 h-3 animate-spin" /> : <Music2 className="w-3 h-3 text-cf-accent" />}
                      Detect Beats ({plan.bpm} BPM)
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        mutatePlan((cur) => ({
                          ...cur,
                          beat_markers: Array.from(new Set([...cur.beat_markers, Number(clipTime.toFixed(2))])).sort((a, b) => a - b),
                        }))
                      }
                    >
                      <Plus className="w-3 h-3" /> Beat @ {clipTime.toFixed(1)}s
                    </Button>
                  </div>
                  <span className="text-[11px] font-mono text-cf-dim">
                    {plan.beat_markers.length} beat marker(s)
                  </span>
                </div>

                {plan.beat_markers.length > 0 && (
                  <div className="flex flex-wrap gap-1 max-h-16 overflow-y-auto pt-1">
                    {plan.beat_markers.slice(0, 24).map((b) => (
                      <button
                        key={b}
                        type="button"
                        onClick={() => seekLocal(b)}
                        onContextMenu={(e) => {
                          e.preventDefault();
                          mutatePlan((cur) => ({
                            ...cur,
                            beat_markers: cur.beat_markers.filter((m) => m !== b),
                          }));
                        }}
                        title="Click to jump · Right-click to remove beat marker"
                        className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-cf-deep border border-cf-border text-cf-accent hover:border-cf-accent"
                      >
                        ♪ {b.toFixed(2)}s
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </Card>

            {/* Keyframe Animation Track Editor */}
            <Card className="p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-cf-text flex items-center gap-1.5">
                  <KeyRound className="w-3.5 h-3.5 text-cf-accent" />
                  Keyframe Animation Engine
                </h3>
                <Button size="sm" variant="ghost" onClick={handleSnapKeyframesToBeats}>
                  <Magnet className="w-3 h-3 text-cf-accent" /> Snap to Beats
                </Button>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <select
                  value={activeKfProp}
                  onChange={(e) => {
                    setActiveKfProp(e.target.value);
                    const found = KEYFRAME_PROPS.find((p) => p.id === e.target.value);
                    if (found) setActiveKfValue(found.def);
                  }}
                  className="cf-select text-xs"
                >
                  {KEYFRAME_PROPS.map((p) => (
                    <option key={p.id} value={p.id}>{p.label}</option>
                  ))}
                </select>
                <select
                  value={activeKfEasing}
                  onChange={(e) => setActiveKfEasing(e.target.value as EasingType)}
                  className="cf-select text-xs font-mono"
                >
                  {EASING_OPTIONS.map((es) => (
                    <option key={es} value={es}>{es}</option>
                  ))}
                </select>
                <input
                  type="number"
                  step={0.05}
                  value={activeKfValue}
                  onChange={(e) => setActiveKfValue(parseFloat(e.target.value) || 0)}
                  className="cf-input text-xs font-mono"
                />
                <Button size="sm" onClick={handleAddKeyframeAtPlayhead}>
                  <Plus className="w-3.5 h-3.5" /> Add @ {clipTime.toFixed(1)}s
                </Button>
              </div>

              {plan.keyframe_tracks.length === 0 ? (
                <p className="text-xs text-cf-dim">No custom keyframe tracks yet. Add a keyframe above or click AI Auto-Direct.</p>
              ) : (
                <div className="space-y-2">
                  {plan.keyframe_tracks.map((tr) => (
                    <div key={tr.id} className="p-2.5 rounded-lg bg-cf-deep border border-cf-border space-y-2">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-mono font-semibold text-cf-accent">{tr.property}</span>
                        <div className="flex items-center gap-2">
                          <select
                            value={tr.loop_mode}
                            onChange={(e) =>
                              mutatePlan((cur) => ({
                                ...cur,
                                keyframe_tracks: cur.keyframe_tracks.map((x) =>
                                  x.id === tr.id ? { ...x, loop_mode: e.target.value as KeyframeTrack["loop_mode"] } : x
                                ),
                              }))
                            }
                            className="cf-select py-0.5 text-[10px] font-mono w-24"
                          >
                            <option value="none">No loop</option>
                            <option value="loop">Loop</option>
                            <option value="pingpong">Ping-Pong</option>
                          </select>
                          <button
                            type="button"
                            onClick={() =>
                              mutatePlan((cur) => ({
                                ...cur,
                                keyframe_tracks: cur.keyframe_tracks.filter((x) => x.id !== tr.id),
                              }))
                            }
                            className="text-cf-dim hover:text-cf-error"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-1.5">
                        {tr.keyframes.map((kf, kIdx) => (
                          <div
                            key={`${kf.t}_${kIdx}`}
                            className="inline-flex items-center gap-1.5 px-2 py-1 rounded bg-cf-panel border border-cf-border text-[11px] font-mono"
                          >
                            <button type="button" onClick={() => seekLocal(kf.t)} className="text-cf-accent hover:underline">
                              {kf.t.toFixed(2)}s
                            </button>
                            <span>→ {kf.value}</span>
                            <span className="text-cf-dim">({kf.easing})</span>
                            <button
                              type="button"
                              title="Duplicate keyframe +0.5s"
                              onClick={() =>
                                mutatePlan((cur) => ({
                                  ...cur,
                                  keyframe_tracks: cur.keyframe_tracks.map((x) =>
                                    x.id === tr.id
                                      ? {
                                          ...x,
                                          keyframes: [...x.keyframes, { ...kf, t: Number(Math.min(clip.duration, kf.t + 0.5).toFixed(2)) }].sort(
                                            (a, b) => a.t - b.t
                                          ),
                                        }
                                      : x
                                  ),
                                }))
                              }
                              className="text-cf-dim hover:text-cf-accent"
                            >
                              <Copy className="w-3 h-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                mutatePlan((cur) => ({
                                  ...cur,
                                  keyframe_tracks: cur.keyframe_tracks
                                    .map((x) =>
                                      x.id === tr.id
                                        ? { ...x, keyframes: x.keyframes.filter((_, idx) => idx !== kIdx) }
                                        : x
                                    )
                                    .filter((x) => x.keyframes.length > 0),
                                }))
                              }
                              className="text-cf-dim hover:text-cf-error"
                            >
                              ×
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            {/* Transitions & Applied Effect Stack + AI Rationales */}
            <Card className="p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-cf-text flex items-center gap-1.5">
                  <Layers className="w-3.5 h-3.5 text-cf-accent" />
                  Applied Clip Timeline ({plan.events.length})
                </h3>
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="text-cf-dim">Cuts Transition:</span>
                  <select
                    value={plan.transition_between_cuts}
                    onChange={(e) => mutatePlan((cur) => ({ ...cur, transition_between_cuts: e.target.value }))}
                    className="cf-select py-0.5 text-[11px] font-mono w-32"
                  >
                    {["cut", "fade", "cross_dissolve", "zoom_punch", "whip_pan", "slide_left", "flash_tx", "circle_wipe", "glitch_tx"].map((tx) => (
                      <option key={tx} value={tx}>{tx}</option>
                    ))}
                  </select>
                </div>
              </div>

              {plan.rejected_notes.length > 0 && (
                <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border text-[11px] text-cf-muted space-y-1">
                  <div className="font-mono text-[10px] text-cf-accent uppercase">AI Editorial Restraint Notes</div>
                  {plan.rejected_notes.map((r, i) => (
                    <div key={i}>• {r}</div>
                  ))}
                </div>
              )}

              <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                {plan.events.map((ev) => (
                  <div
                    key={ev.id}
                    className={`p-2.5 rounded-lg border flex flex-col sm:flex-row sm:items-center justify-between gap-2 ${
                      ev.enabled
                        ? "bg-cf-deep border-cf-border"
                        : "bg-cf-panel/50 border-cf-warn/40"
                    }`}
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5 text-xs">
                        <span className="font-mono font-bold text-cf-text">{ev.effect_id}</span>
                        <span className="cf-badge-mono text-[10px] bg-cf-panel border-cf-border text-cf-muted">
                          {ev.start.toFixed(1)}s → {ev.end.toFixed(1)}s · {Math.round(ev.intensity * 100)}%
                        </span>
                        <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/30 uppercase">
                          {ev.source}
                        </span>
                        {ev.requires_confirmation && !ev.confirmed && (
                          <span className="cf-badge-mono text-[10px] bg-cf-warn/15 text-cf-warn border-cf-warn/40">
                            Needs Confirm
                          </span>
                        )}
                      </div>
                      {ev.reason && <p className="text-[11px] text-cf-muted">{ev.reason}</p>}
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      {ev.requires_confirmation && !ev.confirmed ? (
                        <Button
                          size="sm"
                          onClick={() =>
                            mutatePlan((cur) => ({
                              ...cur,
                              events: cur.events.map((x) =>
                                x.id === ev.id ? { ...x, confirmed: true, enabled: true } : x
                              ),
                            }))
                          }
                        >
                          <CheckCircle2 className="w-3 h-3" /> Confirm
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() =>
                            mutatePlan((cur) => ({
                              ...cur,
                              events: cur.events.map((x) =>
                                x.id === ev.id ? { ...x, enabled: !x.enabled } : x
                              ),
                            }))
                          }
                        >
                          {ev.enabled ? "Disable" : "Enable"}
                        </Button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          mutatePlan((cur) => ({
                            ...cur,
                            events: cur.events.filter((x) => x.id !== ev.id),
                          }))
                        }
                        className="p-1 text-cf-dim hover:text-cf-error"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          </div>

          {/* RIGHT 5 COLS: Searchable Effects Library & Dynamic Parameter Inspector */}
          <div className="xl:col-span-5 space-y-4">
            <Card className="p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-cf-text flex items-center gap-1.5">
                  <Sliders className="w-3.5 h-3.5 text-cf-accent" />
                  Effects Library ({filteredCatalog.length})
                </h3>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setFavoritesOnly((f) => !f)}
                    className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium border transition-all ${
                      favoritesOnly ? "bg-cf-moss text-cf-accent border-cf-accent/45" : "border-cf-border text-cf-dim hover:text-cf-text"
                    }`}
                  >
                    <Star className="w-3 h-3" fill={favoritesOnly ? "currentColor" : "none"} /> Favorites
                  </button>
                  <button
                    type="button"
                    onClick={() => setAiOnlyFilter((a) => !a)}
                    className={`px-2.5 py-1 rounded-full text-[11px] font-medium border transition-all ${
                      aiOnlyFilter ? "bg-cf-moss text-cf-accent border-cf-accent/45" : "border-cf-border text-cf-dim hover:text-cf-text"
                    }`}
                  >
                    AI-Safe
                  </button>
                </div>
              </div>

              <div className="relative">
                <Search className="w-3.5 h-3.5 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search transitions, glitch, VHS, slow-mo, color..."
                  className="cf-input pl-8 text-xs"
                />
              </div>

              <div className="flex flex-wrap gap-1.5">
                {CATEGORY_LABELS.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => setSelectedCategory(cat.id)}
                    className={`px-2.5 py-1 rounded-full text-[11px] border transition-all ${
                      selectedCategory === cat.id
                        ? "bg-cf-raised text-cf-accent border-cf-accent/45 font-semibold"
                        : "bg-cf-deep border-cf-border text-cf-muted hover:text-cf-text"
                    }`}
                  >
                    {cat.label}
                  </button>
                ))}
              </div>

              <div className="max-h-64 overflow-y-auto space-y-1.5 pr-1">
                {catalogError && (
                  <div className="p-3 rounded-lg border border-cf-error/40 bg-cf-error/10 text-xs text-cf-error">
                    Failed to load effects catalog: {catalogError}
                  </div>
                )}
                {!catalogError && filteredCatalog.length === 0 && (
                  <p className="p-3 text-xs text-cf-dim text-center">
                    No matching effects in catalog.
                  </p>
                )}
                {filteredCatalog.map((item) => {
                  const active = selectedDef?.id === item.id;
                  const fav = favorites.includes(item.id);
                  return (
                    <div
                      key={item.id}
                      onClick={() => setSelectedDefId(item.id)}
                      className={`p-3 rounded-xl border cursor-pointer transition-all ${
                        active
                          ? "bg-cf-moss/65 border-cf-accent/55 shadow-sm"
                          : "bg-cf-deep/90 border-cf-border hover:border-cf-accent/35"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-cf-text">{item.name}</span>
                        <div className="flex items-center gap-1.5">
                          <span className="text-[10px] font-mono text-cf-dim">{item.render_backend}</span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleFavorite(item.id);
                            }}
                            className={fav ? "text-cf-warn" : "text-cf-dim hover:text-cf-warn"}
                          >
                            <Star className="w-3.5 h-3.5" fill={fav ? "currentColor" : "none"} />
                          </button>
                        </div>
                      </div>
                      <p className="text-[11px] text-cf-muted mt-0.5 line-clamp-2">{item.description}</p>
                    </div>
                  );
                })}
              </div>
            </Card>

            {/* Effect Parameter Inspector */}
            {selectedDef && (
              <Card className="p-4 space-y-3 border-cf-accent/30">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-bold text-cf-text">{selectedDef.name}</div>
                    <div className="text-[11px] font-mono text-cf-dim">
                      {selectedDef.id} · Preview: {selectedDef.preview_mode}
                    </div>
                  </div>
                  {selectedDef.ai_rules.requires_confirmation && (
                    <span className="cf-badge-mono text-[10px] bg-cf-warn/15 text-cf-warn border-cf-warn/40 inline-flex items-center gap-1">
                      <AlertTriangle className="w-3 h-3" /> Confirm
                    </span>
                  )}
                </div>
                <p className="text-xs text-cf-muted">{selectedDef.description}</p>

                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-mono text-cf-dim">
                    {selectedDef.category === "color_grade"
                      ? "Applies stably across full clip range"
                      : "Target timeline span"}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setAddStart(0);
                      setAddDuration(Number(Math.min(selectedDef.max_duration, clip.duration).toFixed(2)));
                    }}
                    className="px-2.5 py-0.5 rounded-full text-[10px] font-mono bg-cf-raised border border-cf-border text-cf-accent hover:border-cf-accent/60 transition-colors"
                  >
                    Whole Clip ({clip.duration.toFixed(1)}s)
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <div>
                    <label className="cf-label">Start (sec)</label>
                    <input
                      type="number"
                      min={0}
                      max={Math.max(0, clip.duration - 0.1)}
                      step={0.1}
                      value={addStart}
                      onChange={(e) => setAddStart(parseFloat(e.target.value) || 0)}
                      className="cf-input text-xs font-mono"
                    />
                  </div>
                  <div>
                    <label className="cf-label">
                      Duration ({selectedDef.min_duration}–{selectedDef.max_duration}s)
                    </label>
                    <input
                      type="number"
                      min={selectedDef.min_duration}
                      max={selectedDef.max_duration}
                      step={0.1}
                      value={addDuration}
                      onChange={(e) => setAddDuration(parseFloat(e.target.value) || selectedDef.default_duration)}
                      className="cf-input text-xs font-mono"
                    />
                  </div>
                </div>

                {selectedDef.parameters.map((param) => (
                  <div key={param.name} className="space-y-1">
                    <div className="flex justify-between text-xs">
                      <label className="cf-label">{param.label}</label>
                      {param.type === "float" && (
                        <span className="font-mono text-cf-accent">
                          {String(paramValues[param.name] ?? param.default)}
                        </span>
                      )}
                    </div>
                    {param.type === "float" ? (
                      <input
                        type="range"
                        min={param.min ?? 0}
                        max={param.max ?? 1}
                        step={param.step ?? 0.05}
                        value={Number(paramValues[param.name] ?? param.default)}
                        onChange={(e) =>
                          setParamValues((prev) => ({ ...prev, [param.name]: parseFloat(e.target.value) }))
                        }
                        className="w-full accent-cf-accent"
                      />
                    ) : param.type === "select" ? (
                      <select
                        value={String(paramValues[param.name] ?? param.default)}
                        onChange={(e) => {
                          setParamValues((prev) => ({ ...prev, [param.name]: e.target.value }));
                          if (param.name === "direction") setAddDirection(e.target.value);
                        }}
                        className="cf-select text-xs"
                      >
                        {param.options.map((opt) => (
                          <option key={opt} value={opt}>{opt}</option>
                        ))}
                      </select>
                    ) : param.type === "bool" ? (
                      <label className="flex items-center gap-2 text-xs text-cf-text">
                        <input
                          type="checkbox"
                          checked={Boolean(paramValues[param.name] ?? param.default)}
                          onChange={(e) =>
                            setParamValues((prev) => ({ ...prev, [param.name]: e.target.checked }))
                          }
                          className="cf-checkbox"
                        />
                        {param.description || param.label}
                      </label>
                    ) : param.type === "color" ? (
                      <input
                        type="color"
                        value={String(paramValues[param.name] ?? param.default)}
                        onChange={(e) =>
                          setParamValues((prev) => ({ ...prev, [param.name]: e.target.value }))
                        }
                        className="h-8 w-20 rounded border border-cf-border bg-cf-deep cursor-pointer"
                      />
                    ) : (
                      <input
                        type="text"
                        value={String(paramValues[param.name] ?? param.default)}
                        onChange={(e) =>
                          setParamValues((prev) => ({ ...prev, [param.name]: e.target.value }))
                        }
                        className="cf-input text-xs"
                      />
                    )}
                  </div>
                ))}

                <Button className="w-full" onClick={handleAddEffect}>
                  <Plus className="w-4 h-4" /> Apply {selectedDef.name} to Clip Timeline
                </Button>
              </Card>
            )}
          </div>
        </div>
      )}

      {plan && (
        <Card className="p-4 cf-step-footer mt-0">
          <div className="text-xs text-cf-muted">
            Save your timeline keyframes &amp; effects before exporting clip{" "}
            <strong className="font-mono text-cf-accent">{clip.id}</strong>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="secondary" onClick={handleSavePlan} disabled={saving}>
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5 text-cf-accent" />}
              Save Effect Plan
            </Button>
            <button
              type="button"
              onClick={async () => {
                await handleSavePlan();
                onRenderClip(clip.id);
              }}
              className="cf-cta-next"
            >
              <Film className="w-3.5 h-3.5" />
              Save &amp; Export Clip
            </button>
          </div>
        </Card>
      )}
    </div>
  );
}
