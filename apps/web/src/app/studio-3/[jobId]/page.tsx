"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Combine,
  Copy,
  Crop,
  Eye,
  EyeOff,
  FileArchive,
  FolderOpen,
  GripVertical,
  ImagePlus,
  Link2,
  Loader2,
  Maximize2,
  Mic,
  Redo2,
  RefreshCw,
  Save,
  Scissors,
  ShieldAlert,
  Smartphone,
  Sparkles,
  Square,
  Star,
  Trash2,
  Undo2,
  Wand2,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import { PanelGalleryModal } from "@/components/studio3/PanelGalleryModal";
import { PanelPickerWorkspace } from "@/components/studio3/PanelPickerWorkspace";
import { TunnelImage } from "@/components/ui/TunnelImage";
import { PanelTrashBinModal } from "@/components/studio3/PanelTrashBinModal";
import { RenderEffectsPanel } from "@/components/studio3/RenderEffectsPanel";
import { ScriptVoicePanel } from "@/components/studio3/ScriptVoicePanel";
import { StoryAnalysisPanel } from "@/components/studio3/StoryAnalysisPanel";
import { SendToPhoneModal, SendToPhoneTarget } from "@/components/studio/SendToPhoneModal";
import { YouTubePostModal, YouTubePostTarget } from "@/components/studio/YouTubePostModal";
import {
  Studio3AnalysisDocument,
  Studio3AspectRatio,
  Studio3Job,
  Studio3Language,
  Studio3MotionEffect,
  Studio3NarrationScript,
  Studio3PanelRecord,
  Studio3PresetId,
  Studio3RetentionWarning,
  Studio3SeriesBible,
  Studio3SourceAttribution,
  Studio3StorySummary,
  Studio3TimelineEdit,
  Studio3TransitionEffect,
  Studio3VfxOverlay,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { ScrollControls } from "@/components/ui/ScrollControls";
import { useStudio } from "@/components/providers/StudioProvider";

const PHASE_TABS = [
  { id: "attribution", label: "1. Setup" },
  { id: "story", label: "2. Story" },
  { id: "script", label: "3. Script & TTS" },
  { id: "export", label: "4. Render" },
] as const;

type RightTabId = (typeof PHASE_TABS)[number]["id"];

const STUDIO3_TRANSITION_OPTIONS: { id: Studio3TransitionEffect; label: string }[] = [
  { id: "cut", label: "Hard Cut" },
  { id: "fade", label: "Crossfade" },
  { id: "fade_fast", label: "Fast Fade" },
  { id: "fade_slow", label: "Slow Fade" },
  { id: "fade_grays", label: "Fade Through Gray" },
  { id: "cross_dissolve", label: "Smooth Dissolve" },
  { id: "blur_dissolve", label: "Blur Dissolve" },
  { id: "morph_cross", label: "Morph Dissolve" },
  { id: "dip_black", label: "Dip to Black" },
  { id: "dip_white", label: "Dip to White" },
  { id: "flash", label: "White Impact Flash" },
  { id: "whip_pan", label: "Whip Pan" },
  { id: "zoom_in", label: "Zoom In Cut" },
  { id: "zoom_out", label: "Zoom Out Reveal" },
  { id: "zoom_punch", label: "Zoom Punch" },
  { id: "zoom_through", label: "Zoom Through" },
  { id: "slide", label: "Slide Left" },
  { id: "slide_right", label: "Slide Right" },
  { id: "slide_up", label: "Slide Up" },
  { id: "slide_down", label: "Slide Down" },
  { id: "push_left", label: "Push Left" },
  { id: "push_right", label: "Push Right" },
  { id: "cover_reveal", label: "Cover Reveal" },
  { id: "reveal_left", label: "Wipe Reveal Left" },
  { id: "circle_wipe", label: "Circle Iris Open" },
  { id: "circle_close", label: "Circle Iris Close" },
  { id: "spin", label: "Radial Spin" },
  { id: "glitch", label: "Glitch Pixelize" },
  { id: "slash_wipe", label: "Vertical Slash" },
  { id: "sword_slash", label: "Diagonal Sword Slash" },
  { id: "diag_wipe", label: "Diagonal Wipe" },
  { id: "rgb_split", label: "RGB Slice" },
  { id: "split_open", label: "Split Screen Open" },
  { id: "curtain", label: "Stage Curtain" },
  { id: "blinds", label: "Venetian Blinds" },
  { id: "pixel_dissolve", label: "Pixel Dissolve" },
  { id: "shatter_tx", label: "Diamond Shatter" },
  { id: "ink_wipe", label: "Ink Splatter Wipe" },
  { id: "page_turn", label: "Comic Page Turn" },
  { id: "film_burn", label: "Film Burn Transition" },
  { id: "light_leak", label: "Light Leak Wipe" },
  { id: "shake_cut", label: "Earthquake Shake Cut" },
  { id: "squeeze_h", label: "Horizontal Squeeze" },
  { id: "wind_left", label: "Wind Gust Sweep" },
  { id: "ripple_tx", label: "Ripple Morph" },
];

const STUDIO3_MOTION_OPTIONS: { id: Studio3MotionEffect; label: string }[] = [
  { id: "ken_burns", label: "Ken Burns" },
  { id: "zoom_in", label: "Slow Zoom In" },
  { id: "zoom_out", label: "Slow Zoom Out" },
  { id: "punch_zoom", label: "Punch Zoom" },
  { id: "crash_zoom", label: "Crash Zoom (Impact)" },
  { id: "zoom_out_reveal", label: "Zoom Out Reveal" },
  { id: "pan_vertical", label: "Vertical Pan" },
  { id: "pan_down", label: "Slow Scroll Down" },
  { id: "pan_up", label: "Slow Scroll Up" },
  { id: "pan_lr", label: "Pan Left-Right" },
  { id: "diagonal", label: "Diagonal Drift" },
  { id: "orbit", label: "Circular Orbit" },
  { id: "handheld", label: "Handheld Drift" },
  { id: "pulse_zoom", label: "Pulse Beat Zoom" },
  { id: "whip_pan_motion", label: "Whip Pan Motion" },
  { id: "dolly_zoom", label: "Dolly Zoom" },
  { id: "bounce", label: "Bounce" },
  { id: "pop_in", label: "Pop In" },
  { id: "shake", label: "Impact Shake" },
  { id: "slight_rotate", label: "Slight Rotate" },
  { id: "parallax_25d", label: "2.5D Parallax" },
  { id: "static", label: "Static" },
];

const STUDIO3_VFX_OPTIONS: { id: Studio3VfxOverlay; label: string }[] = [
  { id: "none", label: "None" },
  { id: "speed_lines", label: "Speed Lines" },
  { id: "focus_lines", label: "Focus Lines" },
  { id: "impact_frame", label: "Impact Frame" },
  { id: "particles", label: "Floating Dust" },
  { id: "sparkles", label: "Sparkles" },
  { id: "embers", label: "Fire Embers" },
  { id: "rain", label: "Anime Rain Streaks" },
  { id: "glow", label: "Soft Glow" },
  { id: "vignette", label: "Cinematic Vignette" },
  { id: "film_grain", label: "Film Grain" },
  { id: "light_leak", label: "Light Leak" },
  { id: "chroma_aberration", label: "Chromatic Aberration" },
  { id: "scanlines", label: "CRT Scanlines" },
  { id: "letterbox", label: "Cinema Letterbox" },
  { id: "flicker", label: "Horror Flicker" },
  { id: "glitch_rgb", label: "RGB Glitch" },
  { id: "bw_to_color", label: "B&W to Color" },
];

function fmtKb(bytes: number): string {
  if (!bytes) return "0 KB";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${Math.round(bytes / 1024)} KB`;
}

interface TrayPanelRowProps {
  jobId: string;
  panel: Studio3PanelRecord;
  idx: number;
  realIdx: number;
  totalCount: number;
  isSel: boolean;
  saving: boolean;
  onDragStartIdx: (realIdx: number) => void;
  onDropIdx: (realIdx: number) => void;
  onSelectPanel: (id: string) => void;
  onMovePanel: (realIdx: number, delta: -1 | 1) => void;
  onToggleHero: (panel: Studio3PanelRecord) => void;
  onToggleKeep: (panel: Studio3PanelRecord) => void;
  onMergeWithNext: (id: string) => void;
  onDeletePanel: (id: string) => void;
}

const TrayPanelRow = React.memo<TrayPanelRowProps>(
  ({
    jobId,
    panel,
    idx,
    realIdx,
    totalCount,
    isSel,
    saving,
    onDragStartIdx,
    onDropIdx,
    onSelectPanel,
    onMovePanel,
    onToggleHero,
    onToggleKeep,
    onMergeWithNext,
    onDeletePanel,
  }) => {
    const thumbUrl = api.getStudio3PanelImageUrl(
      jobId,
      panel.id,
      "original",
      220,
      panel.sha256 ? panel.sha256.slice(0, 8) : ""
    );
    return (
      <div
        draggable
        onDragStart={() => onDragStartIdx(realIdx)}
        onDragOver={(e) => e.preventDefault()}
        onDrop={() => onDropIdx(realIdx)}
        onClick={() => onSelectPanel(panel.id)}
        style={{ contentVisibility: "auto", containIntrinsicSize: "90px" }}
        className={`flex items-center gap-2 p-2 rounded-xl border transition-colors cursor-pointer ${
          isSel
            ? "border-cf-accent bg-cf-moss/40 shadow-[0_0_0_1px_rgb(var(--cf-accent)/0.25)]"
            : "border-cf-border/80 bg-cf-deep/60 hover:border-cf-accent/40"
        } ${!panel.kept ? "opacity-45" : ""}`}
      >
        <GripVertical className="w-3.5 h-3.5 text-cf-dim shrink-0 cursor-grab" />
        <TunnelImage
          src={thumbUrl}
          alt={panel.id}
          compact
          className="w-12 h-16 object-cover rounded-lg border border-cf-border shrink-0 bg-black"
        />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className="text-xs font-semibold text-cf-text">#{idx + 1}</span>
            <span className="text-[11px] text-cf-dim truncate">{panel.id}</span>
            {panel.is_hero && (
              <span className="text-[10px] font-medium px-1.5 py-0.2 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40">
                Hero
              </span>
            )}
            {panel.panel_category === "high_graphic" && (
              <span className="text-[10px] font-medium px-1.5 py-0.2 rounded-full bg-purple-500/20 text-purple-300 border border-purple-500/40">
                Art
              </span>
            )}
            {panel.has_clear_faces && (
              <span className="text-[10px] font-medium px-1.5 py-0.2 rounded-full bg-sky-500/20 text-sky-300 border border-sky-500/40">
                Face
              </span>
            )}
            {panel.is_blank_or_cut && (
              <span className="text-[10px] font-medium px-1.5 py-0.2 rounded-full bg-cf-error/15 text-cf-error border border-cf-error/40">
                Filtered
              </span>
            )}
            {panel.is_tall && (
              <span className="text-[10px] font-medium px-1.5 py-0.2 rounded-full bg-cf-panel text-cf-muted border border-cf-border">
                Tall
              </span>
            )}
          </div>
          <div className="text-[11px] text-cf-dim tabular-nums">
            {panel.width}×{panel.height} · {fmtKb(panel.file_size_bytes)}
            {typeof panel.visual_score === "number" && panel.visual_score > 0
              ? ` · ★${panel.visual_score.toFixed(1)}`
              : ""}
          </div>
          <div className="flex items-center gap-1 pt-0.5" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              onClick={() => onMovePanel(realIdx, -1)}
              disabled={saving || realIdx === 0}
              className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-text disabled:opacity-30"
              title="Move earlier"
            >
              <ArrowUp className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => onMovePanel(realIdx, 1)}
              disabled={saving || realIdx >= totalCount - 1}
              className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-text disabled:opacity-30"
              title="Move later"
            >
              <ArrowDown className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => onToggleHero(panel)}
              disabled={saving}
              className={`p-1 rounded border ${
                panel.is_hero
                  ? "border-amber-400/60 text-amber-300 bg-amber-500/15"
                  : "border-cf-border text-cf-muted hover:text-amber-300"
              }`}
              title="Toggle hero panel"
            >
              <Star className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => onToggleKeep(panel)}
              disabled={saving}
              className={`p-1 rounded border ${
                panel.kept
                  ? "border-cf-accent/40 text-cf-accent"
                  : "border-cf-error/40 text-cf-error"
              }`}
              title={panel.kept ? "Exclude panel" : "Keep panel"}
            >
              {panel.kept ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
            </button>
            <button
              type="button"
              onClick={() => onMergeWithNext(panel.id)}
              disabled={saving || realIdx >= totalCount - 1}
              className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-text disabled:opacity-30"
              title="Merge with next panel"
            >
              <Combine className="w-3 h-3" />
            </button>
            <button
              type="button"
              onClick={() => onDeletePanel(panel.id)}
              disabled={saving}
              className="p-1 rounded border border-cf-error/35 text-cf-error hover:bg-cf-error/15 disabled:opacity-30"
              title="Delete panel permanently (or press Del)"
            >
              <Trash2 className="w-3 h-3" />
            </button>
          </div>
        </div>
      </div>
    );
  }
);
TrayPanelRow.displayName = "TrayPanelRow";

export default function Studio3WorkspacePage() {
  const params = useParams();
  const router = useRouter();
  const jobId = String(params?.jobId || "");
  const { toast } = useStudio();

  const [job, setJob] = useState<Studio3Job | null>(null);
  const [loading, setLoading] = useState(true);
  const [retryUrl, setRetryUrl] = useState("");
  const [fetching, setFetching] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [selectedPanelId, setSelectedPanelId] = useState<string | null>(null);
  const [showExcluded, setShowExcluded] = useState(true);
  const [showSafeZones, setShowSafeZones] = useState(true);
  const [fillFrame, setFillFrame] = useState(true);
  const [framing, setFraming] = useState(false);
  const [rightTab, setRightTab] = useState<RightTabId>("attribution");
  const [dragIdx, setDragIdx] = useState<number | null>(null);

  const [analysisDoc, setAnalysisDoc] = useState<Studio3AnalysisDocument | null>(null);
  const [storyDoc, setStoryDoc] = useState<Studio3StorySummary | null>(null);
  const [seriesBible, setSeriesBible] = useState<Studio3SeriesBible | null>(null);
  const [scriptDoc, setScriptDoc] = useState<Studio3NarrationScript | null>(null);
  const [timelineDoc, setTimelineDoc] = useState<Studio3TimelineEdit | null>(null);
  const [retentionWarnings, setRetentionWarnings] = useState<Studio3RetentionWarning[]>([]);
  const [sendPhoneTarget, setSendPhoneTarget] = useState<SendToPhoneTarget | null>(null);
  const [youtubeTarget, setYoutubeTarget] = useState<YouTubePostTarget | null>(null);
  const [duplicating, setDuplicating] = useState(false);
  const [creatingPart2, setCreatingPart2] = useState(false);
  const [scraperProfile, setScraperProfile] = useState<"auto" | "aggressive_scroll" | "conservative">("auto");
  const [savingStory, setSavingStory] = useState(false);

  const [previewVariant, setPreviewVariant] = useState<"original" | "cleaned">("original");
  const [splitRatio, setSplitRatio] = useState<number>(0.5);
  const [showSplitGuide, setShowSplitGuide] = useState(false);
  const [showCropBox, setShowCropBox] = useState(false);
  const [cropRect, setCropRect] = useState({ x: 0, y: 0, width: 600, height: 800 });
  const [showGallery, setShowGallery] = useState(false);
  const [showTrashBin, setShowTrashBin] = useState(false);
  const [deleteUndoStack, setDeleteUndoStack] = useState<string[]>([]);
  const [deleteRedoStack, setDeleteRedoStack] = useState<string[]>([]);
  const [trayLimit, setTrayLimit] = useState(36);
  const [activeClipId, setActiveClipId] = useState<string | null>(null);
  const [savingTimeline, setSavingTimeline] = useState(false);
  const [workspaceView, setWorkspaceView] = useState<"studio" | "picker">("picker");
  const storyFetchedKeyRef = useRef<string>("");
  const scriptFetchedKeyRef = useRef<string>("");
  const timelineFetchedKeyRef = useRef<string>("");
  const rightPanelRef = useRef<HTMLDivElement | null>(null);

  const [attr, setAttr] = useState<Studio3SourceAttribution>({
    title: "",
    chapter: "",
    link: "",
    creator: "",
  });

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);

  const loadJob = useCallback(
    async (silent = false) => {
      if (!jobId) return;
      if (!silent) setLoading(true);
      try {
        const data = await api.getStudio3Job(jobId);
        setJob(data);
        setRetryUrl((prev) => prev || data.source_url || "");
        setAttr((prev) =>
          prev.title || prev.link || prev.chapter
            ? prev
            : data.source_attribution
        );
        setSelectedPanelId((prev) => {
          if (prev && data.panels.some((p) => p.id === prev)) return prev;
          return data.panels[0]?.id || null;
        });
        if (data.has_story || data.has_analysis) {
          const storyKey = `${data.updated_at}:${data.has_story}:${data.has_analysis}`;
          if (storyFetchedKeyRef.current !== storyKey) {
            storyFetchedKeyRef.current = storyKey;
            api
              .getStudio3Story(jobId)
              .then((s) => {
                setAnalysisDoc(s.analysis);
                setStoryDoc(s.story);
                setSeriesBible(s.series_bible);
              })
              .catch(() => {});
          }
        }
        if (data.has_script || data.has_audio) {
          const scriptKey = `${data.updated_at}:${data.has_script}:${data.has_audio}`;
          if (scriptFetchedKeyRef.current !== scriptKey) {
            scriptFetchedKeyRef.current = scriptKey;
            api
              .getStudio3Script(jobId)
              .then((r) => {
                if (r.script) setScriptDoc(r.script);
              })
              .catch(() => {});
          }
        }
        if (data.has_timeline || data.has_render) {
          const tlKey = `${data.updated_at}:${data.has_timeline}:${data.has_render}`;
          if (timelineFetchedKeyRef.current !== tlKey) {
            timelineFetchedKeyRef.current = tlKey;
            api
              .getStudio3Timeline(jobId)
              .then((r) => {
                if (r.timeline) setTimelineDoc(r.timeline);
                setRetentionWarnings(r.retention_warnings || []);
              })
              .catch(() => {});
          }
        }
      } catch (err) {
        if (!silent) {
          toast.error(err instanceof Error ? err.message : "Could not load Studio 3 job");
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [jobId, toast]
  );

  useEffect(() => {
    loadJob(false);
  }, [loadJob]);

  // Poll while fetching/processing/analyzing
  useEffect(() => {
    if (!job || !["queued", "fetching", "processing", "analyzing", "scripting", "voicing", "rendering"].includes(job.status)) {
      return;
    }
    if (job.status === "queued" && !job.source_url) return;
    const t = setInterval(() => loadJob(true), 2200);
    return () => clearInterval(t);
  }, [job, loadJob]);

  const handleFetchRetry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!retryUrl.trim()) {
      toast.error("Enter a chapter URL to fetch.");
      return;
    }
    setFetching(true);
    try {
      const updated = await api.fetchStudio3Chapter(jobId, retryUrl.trim(), scraperProfile);
      setJob(updated);
      toast.success("Fetching chapter panels...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start fetch");
    } finally {
      setFetching(false);
    }
  };

  const handleCancel = async () => {
    try {
      const updated = await api.cancelStudio3Job(jobId);
      setJob(updated);
      toast.info("Cancelled active fetch.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Cancel failed");
    }
  };

  const handleUploadFiles = async (fileList: FileList | File[], replace = true) => {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;
    setUploading(true);
    try {
      const updated = await api.uploadStudio3Files(jobId, files, replace);
      setJob(updated);
      setSelectedPanelId(updated.panels[0]?.id || null);
      toast.success(`Loaded ${updated.panels.length} panels`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const savePanelMutation = async (payload: {
    ordered_ids?: string[];
    updates?: { id: string; kept?: boolean; is_hero?: boolean }[];
    source_attribution?: Studio3SourceAttribution;
    settings?: Studio3Job["settings"];
  }) => {
    setSaving(true);
    try {
      const updated = await api.patchStudio3Panels(jobId, payload);
      setJob(updated);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not save panel change");
    } finally {
      setSaving(false);
    }
  };

  const toggleKeep = useCallback(
    (panel: Studio3PanelRecord) => {
      setJob((prev) =>
        prev
          ? {
              ...prev,
              panels: prev.panels.map((p) => (p.id === panel.id ? { ...p, kept: !panel.kept } : p)),
            }
          : prev
      );
      savePanelMutation({ updates: [{ id: panel.id, kept: !panel.kept }] });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [jobId]
  );

  const toggleHero = useCallback(
    (panel: Studio3PanelRecord) => {
      setJob((prev) =>
        prev
          ? {
              ...prev,
              panels: prev.panels.map((p) =>
                p.id === panel.id ? { ...p, is_hero: !panel.is_hero } : p
              ),
            }
          : prev
      );
      savePanelMutation({ updates: [{ id: panel.id, is_hero: !panel.is_hero }] });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [jobId]
  );

  const movePanel = useCallback(
    (index: number, delta: -1 | 1) => {
      if (!job) return;
      const nextIdx = index + delta;
      if (nextIdx < 0 || nextIdx >= job.panels.length) return;
      const copy = [...job.panels];
      const [moved] = copy.splice(index, 1);
      copy.splice(nextIdx, 0, moved);
      setJob((prev) => (prev ? { ...prev, panels: copy } : prev));
      savePanelMutation({ ordered_ids: copy.map((p) => p.id) });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [job, jobId]
  );

  const handleDropReorder = (targetIdx: number) => {
    if (dragIdx === null || dragIdx === targetIdx || !job) return;
    const copy = [...job.panels];
    const [moved] = copy.splice(dragIdx, 1);
    copy.splice(targetIdx, 0, moved);
    setDragIdx(null);
    savePanelMutation({ ordered_ids: copy.map((p) => p.id) });
  };

  const visiblePanels = useMemo(() => {
    if (!job) return [];
    return showExcluded ? job.panels : job.panels.filter((p) => p.kept);
  }, [job, showExcluded]);

  const selectedPanel = useMemo(
    () => job?.panels.find((p) => p.id === selectedPanelId) || job?.panels[0] || null,
    [job, selectedPanelId]
  );

  const selectedVisIdx = useMemo(
    () => (selectedPanel ? visiblePanels.findIndex((p) => p.id === selectedPanel.id) : -1),
    [visiblePanels, selectedPanel]
  );
  const selectedRealIdx = useMemo(
    () => (selectedPanel && job ? job.panels.findIndex((p) => p.id === selectedPanel.id) : -1),
    [job, selectedPanel]
  );
  const trashCount = job?.deleted_panels?.length || 0;

  const keptCount = useMemo(() => (job ? job.panels.filter((p) => p.kept).length : 0), [job]);
  const isBusy = Boolean(
    job && ["fetching", "processing", "analyzing", "scripting", "voicing", "rendering"].includes(job.status)
  );

  useEffect(() => {
    if (selectedPanel) {
      setCropRect({ x: 0, y: 0, width: selectedPanel.width, height: selectedPanel.height });
      if (!selectedPanel.cleaned_path) setPreviewVariant("original");
    }
  }, [selectedPanel]);

  const handleSlicePanels = async () => {
    try {
      const updated = await api.processStudio3Panels(jobId);
      setJob(updated);
      toast.success("Stitching & gutter panel slicing started...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start slicing");
    }
  };

  const handleAnalyzeStory = async () => {
    try {
      const updated = await api.analyzeStudio3Chapter(jobId, false);
      setJob(updated);
      setRightTab("story");
      toast.success("Running RapidOCR + Nemotron visual curation & story builder...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start analysis");
    }
  };

  const handleQuickGenerateScript = async () => {
    if (!job) return;
    setRightTab("script");
    try {
      const res = await api.generateStudio3Script(jobId, {
        preset: job.settings.preset,
        target_duration_sec: job.settings.target_duration_sec,
        language: job.settings.language,
        custom_instruction: job.settings.custom_instruction,
        loop_ending: job.settings.loop_ending,
      });
      setScriptDoc(res.script);
      if (res.job) setJob(res.job);
      toast.success(`Generated ${res.script.lines.length} script beats`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not generate script");
    }
  };

  const handleQuickSynthesizeAll = async () => {
    if (!job) return;
    setRightTab("script");
    try {
      const res = await api.synthesizeStudio3Voice(jobId, {
        voice_id: job.settings.voice_id,
        voice_engine: job.settings.voice_engine,
        voice_speed: job.settings.voice_speed,
        voice_pitch_semitones: job.settings.voice_pitch_semitones,
        voice_mode: job.settings.voice_mode,
        line_ids: null,
      });
      if (res.job) setJob(res.job);
      toast.success("Voice synthesis started...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start voice synthesis");
    }
  };

  const handleSplitSelected = async () => {
    if (!selectedPanel) return;
    setSaving(true);
    try {
      const updated = await api.splitStudio3Panel(jobId, selectedPanel.id, splitRatio);
      setJob(updated);
      setShowSplitGuide(false);
      toast.success("Panel split in reading order");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Split failed");
    } finally {
      setSaving(false);
    }
  };

  const handleCropSelected = async () => {
    if (!selectedPanel) return;
    setSaving(true);
    try {
      const updated = await api.cropStudio3Panel(jobId, selectedPanel.id, cropRect);
      setJob(updated);
      setShowCropBox(false);
      toast.success("Panel cropped");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Crop failed");
    } finally {
      setSaving(false);
    }
  };

  const handleMergeWithNext = async (panelId: string) => {
    if (!job) return;
    const idx = job.panels.findIndex((p) => p.id === panelId);
    if (idx === -1 || idx + 1 >= job.panels.length) return;
    setSaving(true);
    try {
      const updated = await api.mergeStudio3Panels(jobId, [job.panels[idx].id, job.panels[idx + 1].id]);
      setJob(updated);
      const mergedTarget = updated.panels[Math.min(idx, updated.panels.length - 1)];
      if (mergedTarget) setSelectedPanelId(mergedTarget.id);
      toast.success("Merged consecutive panels");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Merge failed");
    } finally {
      setSaving(false);
    }
  };

  const handleAutoFrameAll = async () => {
    if (!job) return;
    setFraming(true);
    try {
      const updated = await api.autoFrameStudio3Panels(jobId, {
        aspect_ratio: job.settings.aspect_ratio,
        stack_short_panels: true,
      });
      setJob(updated);
      setSelectedPanelId(updated.panels[0]?.id || null);
      toast.success(updated.stage_message || `Auto-cropped all panels to ${job.settings.aspect_ratio}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Auto-crop failed");
    } finally {
      setFraming(false);
    }
  };

  const handleDeletePanel = useCallback(
    async (panelId: string, recordHistory = true) => {
      if (!job || saving) return;
      const prevPanels = job.panels;
      const prevIdx = prevPanels.findIndex((p) => p.id === panelId);
      const nextLocal = prevPanels.filter((p) => p.id !== panelId);
      // Instant optimistic removal for snappy button & Delete-key response
      setJob((prev) => (prev ? { ...prev, panels: nextLocal } : prev));
      if (selectedPanelId === panelId) {
        const fallback = nextLocal[Math.min(prevIdx, nextLocal.length - 1)] || null;
        setSelectedPanelId(fallback ? fallback.id : null);
      }
      setSaving(true);
      try {
        const updated = await api.deleteStudio3Panel(jobId, panelId);
        setJob(updated);
        if (recordHistory) {
          setDeleteUndoStack((prev) => [...prev, panelId]);
          setDeleteRedoStack([]);
        }
        toast.success("Moved panel to Bin (Ctrl+Z to Undo)");
      } catch (err) {
        setJob((prev) => (prev ? { ...prev, panels: prevPanels } : prev));
        toast.error(err instanceof Error ? err.message : "Could not delete panel");
      } finally {
        setSaving(false);
      }
    },
    [job, jobId, saving, selectedPanelId, toast]
  );

  const handleRestorePanel = useCallback(
    async (panelId: string) => {
      if (!job || saving) return;
      setSaving(true);
      try {
        const updated = await api.restoreStudio3Panel(jobId, panelId);
        setJob(updated);
        setSelectedPanelId(panelId);
        toast.success("Restored panel to original position");
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Could not restore panel");
      } finally {
        setSaving(false);
      }
    },
    [job, jobId, saving, toast]
  );

  const handleUndoDelete = useCallback(async () => {
    if (!job || saving || deleteUndoStack.length === 0) return;
    const pid = deleteUndoStack[deleteUndoStack.length - 1];
    setSaving(true);
    try {
      const updated = await api.restoreStudio3Panel(jobId, pid);
      setJob(updated);
      setSelectedPanelId(pid);
      setDeleteUndoStack((prev) => prev.slice(0, -1));
      setDeleteRedoStack((prev) => [...prev, pid]);
      toast.success("Undid delete — restored to original index");
    } catch (err) {
      // Remove stale ID if no longer in Bin
      setDeleteUndoStack((prev) => prev.slice(0, -1));
      toast.error(err instanceof Error ? err.message : "Undo failed");
    } finally {
      setSaving(false);
    }
  }, [job, jobId, saving, deleteUndoStack, toast]);

  const handleRedoDelete = useCallback(async () => {
    if (!job || saving || deleteRedoStack.length === 0) return;
    const pid = deleteRedoStack[deleteRedoStack.length - 1];
    const prevIdx = job.panels.findIndex((p) => p.id === pid);
    setSaving(true);
    try {
      const updated = await api.deleteStudio3Panel(jobId, pid);
      setJob(updated);
      if (selectedPanelId === pid) {
        const nextFocus = updated.panels[Math.min(Math.max(0, prevIdx), updated.panels.length - 1)];
        setSelectedPanelId(nextFocus ? nextFocus.id : null);
      }
      setDeleteRedoStack((prev) => prev.slice(0, -1));
      setDeleteUndoStack((prev) => [...prev, pid]);
      toast.success("Redid delete — moved back to Bin");
    } catch (err) {
      setDeleteRedoStack((prev) => prev.slice(0, -1));
      toast.error(err instanceof Error ? err.message : "Redo failed");
    } finally {
      setSaving(false);
    }
  }, [job, jobId, saving, deleteRedoStack, selectedPanelId, toast]);

  const handlePurgeTrash = useCallback(
    async (panelId?: string) => {
      if (!job || saving) return;
      setSaving(true);
      try {
        const updated = await api.purgeStudio3Trash(jobId, panelId);
        setJob(updated);
        if (panelId) {
          setDeleteUndoStack((prev) => prev.filter((id) => id !== panelId));
          setDeleteRedoStack((prev) => prev.filter((id) => id !== panelId));
        } else {
          setDeleteUndoStack([]);
          setDeleteRedoStack([]);
        }
        toast.success(panelId ? "Deleted permanently from Bin" : "Emptied Trash Bin");
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Could not empty Bin");
      } finally {
        setSaving(false);
      }
    },
    [job, jobId, saving, toast]
  );

  // Keyboard Delete, Ctrl+Z/Y Undo/Redo, and Left/Right arrow navigation (unless typing in a field)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tgt = e.target as HTMLElement | null;
      if (
        tgt &&
        (["INPUT", "TEXTAREA", "SELECT"].includes(tgt.tagName) || tgt.isContentEditable)
      ) {
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          handleRedoDelete();
        } else {
          handleUndoDelete();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        handleRedoDelete();
        return;
      }
      if (workspaceView === "picker" || showTrashBin) return;
      if (e.key === "Delete") {
        if (!selectedPanelId) return;
        e.preventDefault();
        handleDeletePanel(selectedPanelId);
        return;
      }
      if (!showGallery && (e.key === "ArrowLeft" || e.key === "ArrowRight") && visiblePanels.length > 0) {
        const curIdx = selectedPanelId
          ? visiblePanels.findIndex((p) => p.id === selectedPanelId)
          : 0;
        const safeCur = curIdx >= 0 ? curIdx : 0;
        const nextIdx =
          e.key === "ArrowLeft"
            ? Math.max(0, safeCur - 1)
            : Math.min(visiblePanels.length - 1, safeCur + 1);
        e.preventDefault();
        setSelectedPanelId(visiblePanels[nextIdx].id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    selectedPanelId,
    handleDeletePanel,
    handleUndoDelete,
    handleRedoDelete,
    showGallery,
    showTrashBin,
    visiblePanels,
    workspaceView,
  ]);

  const handleSaveStoryEdits = async (
    nextAnalysis: Studio3AnalysisDocument | null,
    nextStory: Studio3StorySummary | null
  ) => {
    setSavingStory(true);
    try {
      const res = await api.saveStudio3Story(jobId, { analysis: nextAnalysis, story: nextStory });
      setAnalysisDoc(res.analysis);
      setStoryDoc(res.story);
      setSeriesBible(res.series_bible);
      toast.success("Saved story & OCR corrections");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not save story");
    } finally {
      setSavingStory(false);
    }
  };

  if (loading || !job) {
    return (
      <div className="py-20 text-center space-y-3 text-cf-muted">
        <Loader2 className="w-6 h-6 animate-spin text-cf-accent mx-auto" />
        <p className="text-xs">Loading Studio 3 workspace...</p>
      </div>
    );
  }

  const workflowNext = (() => {
    if (job.panels.length === 0) {
      return {
        stepNum: 1,
        title: "Upload or Fetch Chapter Panels",
        cta: "Upload Chapter Files",
        action: () => fileInputRef.current?.click(),
      };
    }
    if (!job.panels_sliced) {
      return {
        stepNum: 2,
        title: "Slice & Shorts-Fit Panels",
        cta: "Next: Slice & Shorts-Fit Panels",
        action: handleSlicePanels,
      };
    }
    if (!job.has_story) {
      return {
        stepNum: 3,
        title: "Extract OCR Dialogue & Story",
        cta: "Next: Analyze Story (OCR + Nemotron)",
        action: handleAnalyzeStory,
      };
    }
    if (!job.has_script) {
      return {
        stepNum: 4,
        title: "Generate Script & Hooks",
        cta: "Next: Generate Script & 4 Hooks",
        action: handleQuickGenerateScript,
      };
    }
    if (!job.has_audio) {
      return {
        stepNum: 5,
        title: "Synthesize Voice Narration",
        cta: "Next: Synthesize Narration Voice",
        action: handleQuickSynthesizeAll,
      };
    }
    return {
      stepNum: 6,
      title: "Ready for Video Render (Phase 4)",
      cta: rightTab === "export" ? "Next: Jump to Export MP4" : "Next: Open Render Tab",
      action: () => {
        const focusExportControls = () => {
          const exportBox = document.getElementById("studio3-export-actions");
          if (exportBox) {
            exportBox.scrollIntoView({ behavior: "smooth", block: "center" });
            exportBox.classList.add("ring-2", "ring-cf-accent");
            window.setTimeout(() => {
              exportBox.classList.remove("ring-2", "ring-cf-accent");
            }, 1500);
          } else {
            rightPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
          }
        };
        if (rightTab !== "export") {
          setRightTab("export");
          window.setTimeout(focusExportControls, 90);
        } else {
          focusExportControls();
        }
      },
    };
  })();

  return (
    <div className="space-y-5 cf-animate-enter">
      {/* Top Command Bar */}
      <Card className="p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <Link href="/studio-3">
              <Button size="sm" variant="secondary">
                <ArrowLeft className="w-3.5 h-3.5" />
                Hub
              </Button>
            </Link>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <BookOpen className="w-4 h-4 text-cf-accent shrink-0" />
                <h1 className="text-lg font-semibold text-cf-text truncate">{job.name}</h1>
                <span className="text-[11px] font-medium capitalize px-2.5 py-0.5 rounded-full bg-cf-moss border border-cf-accent/35 text-cf-accent">
                  {job.settings.mode} mode
                </span>
              </div>
              <p className="text-xs text-cf-dim truncate mt-0.5">
                {keptCount} of {job.panels.length} panels active · {job.settings.aspect_ratio} target
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {isBusy ? (
              <Button size="sm" variant="secondary" onClick={handleCancel}>
                <Square className="w-3.5 h-3.5 text-cf-error" />
                Cancel
              </Button>
            ) : (
              <Button size="sm" variant="secondary" onClick={() => loadJob(false)}>
                <RefreshCw className="w-3.5 h-3.5" />
                Refresh
              </Button>
            )}
            <Button
              size="sm"
              variant="secondary"
              disabled={duplicating || isBusy}
              onClick={async () => {
                setDuplicating(true);
                try {
                  const dup = await api.duplicateStudio3Job(jobId);
                  toast.success(`Duplicated to ${dup.name}`);
                  router.push(`/studio-3/${dup.job_id}`);
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : "Duplicate failed");
                } finally {
                  setDuplicating(false);
                }
              }}
              title="Create an independent copy of this Studio 3 project"
            >
              <Copy className="w-3.5 h-3.5" />
              Duplicate
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={creatingPart2 || isBusy}
              onClick={async () => {
                setCreatingPart2(true);
                try {
                  const nextEp = await api.createStudio3Job({
                    previous_job_id: jobId,
                    start_fetch: false,
                  });
                  toast.success("Created Part 2 workspace with carried-over voice & continuity hook");
                  router.push(`/studio-3/${nextEp.job_id}`);
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : "Could not create next part");
                } finally {
                  setCreatingPart2(false);
                }
              }}
              title="Start Part 2 / Next Chapter inheriting voice, preset pack, and 'Previously on' continuity hook"
            >
              {creatingPart2 ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
              Part 2 / Next
            </Button>
          </div>
        </div>

        {/* Link Fetch / Try Another URL + Preset Quick Controls */}
        <form onSubmit={handleFetchRetry} className="grid grid-cols-1 lg:grid-cols-12 gap-2.5 pt-2 border-t border-cf-border/70">
          <div className="lg:col-span-6 flex gap-2">
            <div className="relative flex-1">
              <Link2 className="w-3.5 h-3.5 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="url"
                value={retryUrl}
                onChange={(e) => setRetryUrl(e.target.value)}
                placeholder="Paste chapter URL (try another site if blocked)..."
                className="cf-input pl-8 text-xs"
                disabled={isBusy || fetching}
              />
            </div>
            <select
              value={scraperProfile}
              onChange={(e) =>
                setScraperProfile(e.target.value as "auto" | "aggressive_scroll" | "conservative")
              }
              title="Scraper resilience preset (use Deep Scroll for lazy-loaded sites, Gentle for rate-limited sites)"
              className="cf-input text-xs w-36 shrink-0"
              disabled={isBusy || fetching}
            >
              <option value="auto">Scraper: Auto</option>
              <option value="aggressive_scroll">Deep JS Scroll</option>
              <option value="conservative">Gentle / Slow</option>
            </select>
            <Button type="submit" size="sm" disabled={isBusy || fetching}>
              {fetching || isBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : "Fetch URL"}
            </Button>
          </div>

          <div className="lg:col-span-6 grid grid-cols-3 gap-2">
            <select
              value={job.settings.preset}
              onChange={(e) =>
                savePanelMutation({
                  settings: { ...job.settings, preset: e.target.value as Studio3PresetId },
                })
              }
              className="cf-input text-xs"
            >
              <option value="recap_narrator">Recap Narrator</option>
              <option value="pov">POV</option>
              <option value="villain">Villain</option>
              <option value="hype">Hype</option>
              <option value="emotional">Emotional</option>
              <option value="comedy">Comedy</option>
              <option value="mystery">Mystery</option>
            </select>

            <select
              value={job.settings.target_duration_sec}
              onChange={(e) =>
                savePanelMutation({
                  settings: { ...job.settings, target_duration_sec: Number(e.target.value) },
                })
              }
              className="cf-input text-xs"
            >
              <option value={30}>30s Short</option>
              <option value={45}>45s Short</option>
              <option value={60}>60s Short</option>
              <option value={90}>90s Recap</option>
            </select>

            <select
              value={job.settings.language}
              onChange={(e) =>
                savePanelMutation({
                  settings: { ...job.settings, language: e.target.value as Studio3Language },
                })
              }
              className="cf-input text-xs"
            >
              <option value="en">English</option>
              <option value="hi">Hindi (हिन्दी)</option>
              <option value="hinglish">Hinglish</option>
            </select>
          </div>
        </form>

        {/* Guided Workflow Progress Pills (Switch Tabs — Primary Next Actions sit below each step's settings) */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2.5 border-t border-cf-border/70">
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
            {[
              { n: 1, label: "1. Panels", done: job.panels.length > 0, tab: "attribution" as RightTabId },
              { n: 2, label: "2. Slice & Fit", done: Boolean(job.panels_sliced), tab: "attribution" as RightTabId },
              { n: 3, label: "3. Story & OCR", done: Boolean(job.has_story), tab: "story" as RightTabId },
              { n: 4, label: "4. Script", done: Boolean(job.has_script), tab: "script" as RightTabId },
              { n: 5, label: "5. Voice TTS", done: Boolean(job.has_audio), tab: "script" as RightTabId },
              { n: 6, label: "6. Render", done: Boolean(job.has_render), tab: "export" as RightTabId },
            ].map((st) => {
              const isCurrent = workflowNext.stepNum === st.n;
              return (
                <button
                  key={st.n}
                  type="button"
                  onClick={() => {
                    if (workspaceView !== "studio") setWorkspaceView("studio");
                    setRightTab(st.tab);
                  }}
                  className={`px-2.5 py-1 rounded-full border transition flex items-center gap-1 cursor-pointer ${
                    st.done
                      ? "border-cf-accent/45 bg-cf-moss/30 text-cf-accent"
                      : isCurrent
                      ? "border-amber-400/70 bg-amber-500/15 text-amber-200 font-bold"
                      : "border-cf-border bg-cf-deep text-cf-dim hover:text-cf-text"
                  }`}
                >
                  {st.done && <CheckCircle2 className="w-3 h-3 shrink-0" />}
                  <span>{st.label}</span>
                </button>
              );
            })}
          </div>
          <span className="text-[11px] text-cf-dim">
            Review each section top-to-bottom — Next buttons appear at the bottom of each step
          </span>
        </div>

        {/* Live Progress or Blocked Warning */}
        {isBusy && (
          <div className="space-y-1.5 pt-1">
            <div className="flex items-center justify-between text-xs font-mono">
              <span className="text-cf-accent flex items-center gap-1.5">
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                {job.stage_message}
              </span>
              <span>{Math.round(job.progress * 100)}%</span>
            </div>
            <Progress value={Math.round(job.progress * 100)} />
          </div>
        )}

        {(job.blocked_reason || job.error) && (
          <div className="rounded-2xl border border-amber-500/40 bg-amber-950/20 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="space-y-1 text-xs">
              <div className="font-bold text-amber-300 flex items-center gap-1.5">
                {job.blocked_reason ? (
                  <ShieldAlert className="w-4 h-4 shrink-0" />
                ) : (
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                )}
                {job.blocked_reason
                  ? "Site Protection Detected (No Bypass Used)"
                  : job.has_script || job.panels.length > 0
                    ? "Render / Processing Failed"
                    : "Fetch Failed"}
              </div>
              <p className="text-amber-100/85 leading-relaxed">
                {job.blocked_reason || job.error}
              </p>
            </div>
            <div className="flex flex-wrap gap-2 shrink-0">
              <Button size="sm" variant="secondary" onClick={() => fileInputRef.current?.click()}>
                <ImagePlus className="w-3.5 h-3.5" />
                Upload Images / ZIP / PDF
              </Button>
            </div>
          </div>
        )}
      </Card>

      {/* Workspace Mode Switch: Manual Panel Picker (9:16 Reel) vs Auto Story Studio */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex p-1 rounded-xl bg-cf-panel border border-cf-border gap-1">
          <button
            type="button"
            onClick={() => setWorkspaceView("picker")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-medium transition ${
              workspaceView === "picker"
                ? "bg-cf-raised text-cf-accent border border-cf-accent/40 shadow-sm"
                : "text-cf-muted hover:text-cf-text"
            }`}
          >
            Manual Panel Picker (9:16 Reel)
          </button>
          <button
            type="button"
            onClick={() => setWorkspaceView("studio")}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-medium transition ${
              workspaceView === "studio"
                ? "bg-cf-raised text-cf-accent border border-cf-accent/40 shadow-sm"
                : "text-cf-muted hover:text-cf-text"
            }`}
          >
            Full Auto Story Studio
          </button>
        </div>
        <span className="text-xs text-cf-dim">
          {workspaceView === "picker"
            ? "Scroll panels inside the fixed 9:16 frame, pick cuts, and generate synced per-panel narration"
            : "Automated Story OCR + AI Script + Preset Packs"}
        </span>
      </div>

      {workspaceView === "picker" ? (
        <PanelPickerWorkspace
          job={job}
          onJobUpdate={(nextJob) => setJob(nextJob)}
          onOpenSendToPhone={(videoUrl) => {
            const out = job.render_outputs;
            setSendPhoneTarget({
              jobId: job.job_id,
              clipIndex: 0,
              title: job.source_attribution.title || job.name,
              defaultCaption: out?.post_pack?.post_txt || out?.post_pack?.description || "",
              videoUrlOverride: videoUrl,
              coverUrlOverride: out?.cover_path
                ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                : null,
              postPackText: out?.post_pack?.post_txt || "",
              sourceStudio: "Studio 3",
            });
          }}
          onOpenYouTube={(videoUrl) => {
            const out = job.render_outputs;
            setYoutubeTarget({
              jobId: job.job_id,
              clipIndex: 0,
              title: job.source_attribution.title || job.name,
              defaultCaption: out?.post_pack?.post_txt || out?.post_pack?.description || "",
              videoUrlOverride: videoUrl,
              coverUrlOverride: out?.cover_path
                ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                : null,
              postPackText: out?.post_pack?.post_txt || "",
              sourceStudio: "Studio 3",
            });
          }}
        />
      ) : (
        <>
      {/* Main Balanced 3-Column Creator Studio (3 + 4 + 5) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
        {/* LEFT: Panel Tray */}
        <Card className="lg:col-span-3 p-3.5 flex flex-col gap-3 lg:h-[710px]">
          <div className="flex items-center justify-between gap-2 shrink-0">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-cf-text">
                Panel Tray <span className="text-cf-muted font-normal">({visiblePanels.length})</span>
              </h2>
              {job.fetch_stats && (
                <p className="text-[11px] text-cf-dim truncate">
                  {job.fetch_stats.adapter} · {job.fetch_stats.filtered_ads_or_small} filtered · {job.fetch_stats.filtered_duplicates} dupes
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => setShowExcluded((v) => !v)}
              className="text-xs px-2.5 py-1 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text transition shrink-0"
            >
              {showExcluded ? "Active Only" : "Show All"}
            </button>
          </div>

          <div className="grid grid-cols-2 gap-1.5 shrink-0">
            <Button
              size="sm"
              variant="secondary"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
              className="w-full"
            >
              <FileArchive className="w-3.5 h-3.5" />
              {uploading ? "Uploading..." : "Upload / Zip"}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={uploading}
              onClick={() => folderInputRef.current?.click()}
              className="w-full"
            >
              <FolderOpen className="w-3.5 h-3.5" />
              Folder
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/*,.zip,.pdf"
              className="hidden"
              onChange={(e) => e.target.files && handleUploadFiles(e.target.files, true)}
            />
            <input
              ref={folderInputRef}
              type="file"
              multiple
              // @ts-expect-error webkitdirectory supported on Chromium browsers
              webkitdirectory=""
              className="hidden"
              onChange={(e) => e.target.files && handleUploadFiles(e.target.files, true)}
            />
          </div>

          {visiblePanels.length === 0 ? (
            <div className="flex-1 flex flex-col items-center justify-center py-12 px-4 text-center border border-dashed border-cf-border rounded-2xl text-xs text-cf-muted space-y-2">
              <ImagePlus className="w-6 h-6 text-cf-dim mx-auto" />
              <p>No panels loaded yet. Fetch a URL above or drop chapter files.</p>
            </div>
          ) : (
            <div className="flex-1 min-h-0 overflow-y-auto pr-1 space-y-2">
              {visiblePanels.slice(0, trayLimit).map((panel, idx) => {
                const realIdx = job.panels.findIndex((p) => p.id === panel.id);
                return (
                  <TrayPanelRow
                    key={panel.id}
                    jobId={job.job_id}
                    panel={panel}
                    idx={idx}
                    realIdx={realIdx}
                    totalCount={job.panels.length}
                    isSel={selectedPanel?.id === panel.id}
                    saving={saving}
                    onDragStartIdx={setDragIdx}
                    onDropIdx={handleDropReorder}
                    onSelectPanel={setSelectedPanelId}
                    onMovePanel={movePanel}
                    onToggleHero={toggleHero}
                    onToggleKeep={toggleKeep}
                    onMergeWithNext={handleMergeWithNext}
                    onDeletePanel={handleDeletePanel}
                  />
                );
              })}
              {visiblePanels.length > trayLimit && (
                <div className="flex items-center justify-center gap-2 py-2">
                  <Button size="sm" variant="secondary" onClick={() => setTrayLimit((n) => n + 36)}>
                    Load Next {Math.min(36, visiblePanels.length - trayLimit)} ({visiblePanels.length - trayLimit} left)
                  </Button>
                  <Button size="sm" variant="secondary" onClick={() => setTrayLimit(visiblePanels.length)}>
                    Show All ({visiblePanels.length})
                  </Button>
                </div>
              )}
            </div>
          )}
        </Card>

        {/* CENTER: Safe-Zone Stage & Framing Controls */}
        <Card className="lg:col-span-4 p-3.5 flex flex-col justify-between gap-3 lg:h-[710px]">
          <div className="flex flex-wrap items-center justify-between gap-2 shrink-0">
            <h2 className="text-sm font-semibold text-cf-text">
              {job.settings.aspect_ratio} Stage Preview
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              <label
                className="inline-flex items-center gap-1.5 text-xs text-cf-muted cursor-pointer px-2 py-1 rounded-lg bg-cf-deep border border-cf-border"
                title="Fill entire screen edge-to-edge using detected focal point (zero black sides)"
              >
                <input
                  type="checkbox"
                  checked={fillFrame}
                  onChange={(e) => setFillFrame(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                Fill
              </label>
              <label className="inline-flex items-center gap-1.5 text-xs text-cf-muted cursor-pointer px-2 py-1 rounded-lg bg-cf-deep border border-cf-border">
                <input
                  type="checkbox"
                  checked={showSafeZones}
                  onChange={(e) => setShowSafeZones(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                Safe Zones
              </label>
              <select
                value={job.settings.aspect_ratio}
                onChange={(e) =>
                  savePanelMutation({
                    settings: { ...job.settings, aspect_ratio: e.target.value as Studio3AspectRatio },
                  })
                }
                className="cf-input py-1 px-2.5 text-xs w-auto"
              >
                <option value="9:16">9:16</option>
                <option value="1:1">1:1</option>
                <option value="16:9">16:9</option>
              </select>
            </div>
          </div>

          <div className="flex-1 min-h-0 flex items-center justify-center bg-cf-deep/90 rounded-2xl border border-cf-border/80 p-3">
            <div
              className={`relative bg-cf-deep rounded-xl overflow-hidden border border-cf-border flex items-center justify-center ${
                job.settings.aspect_ratio === "9:16"
                  ? "w-[260px] h-[462px]"
                  : job.settings.aspect_ratio === "1:1"
                  ? "w-[300px] h-[300px]"
                  : "w-full aspect-video"
              }`}
            >
              {selectedPanel ? (
                <>
                  <TunnelImage
                    src={api.getStudio3PanelImageUrl(
                      job.job_id,
                      selectedPanel.id,
                      selectedPanel.cleaned_path ? previewVariant : "original",
                      900,
                      selectedPanel.sha256 ? selectedPanel.sha256.slice(0, 8) : ""
                    )}
                    alt={selectedPanel.id}
                    eager
                    retryLabel={`${selectedPanel.id} failed to load`}
                    className={fillFrame ? "w-full h-full object-cover" : "w-full h-full object-contain"}
                    style={
                      fillFrame
                        ? {
                            objectPosition: `${Math.round((selectedPanel.focal_x ?? 0.5) * 100)}% ${Math.round(
                              (selectedPanel.focal_y ?? 0.45) * 100
                            )}%`,
                          }
                        : undefined
                    }
                  />
                  {showSplitGuide && (
                    <div
                      className="pointer-events-none absolute inset-x-0 border-t-2 border-dashed border-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.9)]"
                      style={{ top: `${Math.round(splitRatio * 100)}%` }}
                    />
                  )}
                  {showSafeZones && job.settings.aspect_ratio === "9:16" && (
                    <div className="pointer-events-none absolute inset-0">
                      <div className="absolute inset-x-0 top-0 h-[12%] border-b border-dashed border-cf-accent/50 bg-black/25 flex items-center justify-center text-[9px] font-mono text-cf-accent/80">
                        Top Safe Margin
                      </div>
                      <div className="absolute inset-y-[18%] right-0 w-[16%] border-l border-dashed border-cf-accent/40 bg-black/20 flex items-center justify-center text-[9px] font-mono text-cf-accent/70 [writing-mode:vertical-rl]">
                        Likes/Comments UI
                      </div>
                      <div className="absolute inset-x-0 bottom-0 h-[20%] border-t border-dashed border-cf-accent/50 bg-black/30 flex items-center justify-center text-[9px] font-mono text-cf-accent/80">
                        Caption &amp; Title Zone
                      </div>
                    </div>
                  )}
                  {visiblePanels.length > 1 && (
                    <>
                      <button
                        type="button"
                        onClick={() =>
                          selectedVisIdx > 0 &&
                          setSelectedPanelId(visiblePanels[selectedVisIdx - 1].id)
                        }
                        disabled={selectedVisIdx <= 0}
                        title="Previous panel (Left Arrow)"
                        aria-label="Previous panel"
                        className="absolute left-1.5 top-1/2 -translate-y-1/2 p-1.5 rounded-full bg-black/65 border border-white/15 text-white hover:border-cf-accent hover:text-cf-accent disabled:opacity-20 transition"
                      >
                        <ChevronLeft className="w-4 h-4" />
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          selectedVisIdx >= 0 &&
                          selectedVisIdx < visiblePanels.length - 1 &&
                          setSelectedPanelId(visiblePanels[selectedVisIdx + 1].id)
                        }
                        disabled={selectedVisIdx < 0 || selectedVisIdx >= visiblePanels.length - 1}
                        title="Next panel (Right Arrow)"
                        aria-label="Next panel"
                        className="absolute right-1.5 top-1/2 -translate-y-1/2 p-1.5 rounded-full bg-black/65 border border-white/15 text-white hover:border-cf-accent hover:text-cf-accent disabled:opacity-20 transition"
                      >
                        <ChevronRight className="w-4 h-4" />
                      </button>
                    </>
                  )}
                </>
              ) : (
                <div className="text-center text-xs text-cf-dim px-4">
                  Select a panel on the left to inspect framing.
                </div>
              )}
            </div>
          </div>

          {/* Center Preview Quick Navigation, Tray Parity Controls, Undo/Redo & Trash Bin */}
          <div className="flex flex-wrap items-center justify-between gap-1.5 px-1">
            <div className="flex flex-wrap items-center gap-1">
              {selectedPanel && (
                <>
                  <button
                    type="button"
                    onClick={() =>
                      selectedVisIdx > 0 && setSelectedPanelId(visiblePanels[selectedVisIdx - 1].id)
                    }
                    disabled={selectedVisIdx <= 0}
                    title="Previous panel (Left Arrow)"
                    className="p-1.5 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text disabled:opacity-30"
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                  </button>
                  <span className="text-[11px] font-mono text-cf-text px-1">
                    {selectedVisIdx >= 0 ? selectedVisIdx + 1 : 1}/{visiblePanels.length}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      selectedVisIdx >= 0 &&
                      selectedVisIdx < visiblePanels.length - 1 &&
                      setSelectedPanelId(visiblePanels[selectedVisIdx + 1].id)
                    }
                    disabled={selectedVisIdx < 0 || selectedVisIdx >= visiblePanels.length - 1}
                    title="Next panel (Right Arrow)"
                    className="p-1.5 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text disabled:opacity-30"
                  >
                    <ChevronRight className="w-3.5 h-3.5" />
                  </button>

                  <button
                    type="button"
                    onClick={() => selectedRealIdx > 0 && movePanel(selectedRealIdx, -1)}
                    disabled={saving || selectedRealIdx <= 0}
                    title="Move earlier in sequence"
                    className="p-1.5 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text disabled:opacity-30"
                  >
                    <ArrowUp className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      selectedRealIdx >= 0 &&
                      selectedRealIdx < job.panels.length - 1 &&
                      movePanel(selectedRealIdx, 1)
                    }
                    disabled={saving || selectedRealIdx < 0 || selectedRealIdx >= job.panels.length - 1}
                    title="Move later in sequence"
                    className="p-1.5 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text disabled:opacity-30"
                  >
                    <ArrowDown className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => toggleHero(selectedPanel)}
                    disabled={saving}
                    title="Toggle hero panel"
                    className={`p-1.5 rounded-lg border bg-cf-deep ${
                      selectedPanel.is_hero
                        ? "border-amber-400/60 text-amber-300 bg-amber-500/15"
                        : "border-cf-border text-cf-muted hover:text-amber-300"
                    }`}
                  >
                    <Star className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => toggleKeep(selectedPanel)}
                    disabled={saving}
                    title={selectedPanel.kept ? "Exclude panel" : "Keep panel"}
                    className={`p-1.5 rounded-lg border bg-cf-deep ${
                      selectedPanel.kept
                        ? "border-cf-accent/40 text-cf-accent"
                        : "border-cf-error/40 text-cf-error"
                    }`}
                  >
                    {selectedPanel.kept ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleMergeWithNext(selectedPanel.id)}
                    disabled={saving || selectedRealIdx < 0 || selectedRealIdx >= job.panels.length - 1}
                    title="Merge with next panel"
                    className="p-1.5 rounded-lg border border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text disabled:opacity-30"
                  >
                    <Combine className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeletePanel(selectedPanel.id)}
                    disabled={saving}
                    title="Move panel to Bin (Del)"
                    className="p-1.5 rounded-lg border border-cf-error/40 bg-cf-error/10 text-cf-error hover:bg-cf-error/25 disabled:opacity-30"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </>
              )}
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={handleUndoDelete}
                disabled={saving || deleteUndoStack.length === 0}
                title="Undo last delete (Ctrl+Z)"
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-cf-border bg-cf-deep text-[11px] font-mono text-cf-muted hover:text-cf-accent disabled:opacity-30"
              >
                <Undo2 className="w-3 h-3" />
                Undo
              </button>
              <button
                type="button"
                onClick={handleRedoDelete}
                disabled={saving || deleteRedoStack.length === 0}
                title="Redo delete (Ctrl+Y)"
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-cf-border bg-cf-deep text-[11px] font-mono text-cf-muted hover:text-cf-accent disabled:opacity-30"
              >
                <Redo2 className="w-3 h-3" />
                Redo
              </button>
              <button
                type="button"
                onClick={() => setShowTrashBin(true)}
                title="Open Deleted Panels Bin to recover panels to original index"
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-cf-border bg-cf-deep text-[11px] font-mono text-cf-text hover:border-cf-accent/50"
              >
                <Trash2 className="w-3 h-3 text-cf-accent" />
                Bin ({trashCount})
              </button>
            </div>
          </div>

          {selectedPanel && (
            <div className="space-y-2.5">
              <div className="text-[11px] font-mono text-cf-muted flex flex-wrap items-center justify-between gap-2 px-1">
                <span>
                  <strong className="text-cf-text">{selectedPanel.id}</strong> ({selectedPanel.width}×{selectedPanel.height})
                  {selectedPanel.face_boxes?.length ? ` · ${selectedPanel.face_boxes.length} face(s)` : ""}
                </span>
                <div className="flex items-center gap-1.5">
                  {selectedPanel.cleaned_path && (
                    <button
                      type="button"
                      onClick={() => setPreviewVariant((v) => (v === "original" ? "cleaned" : "original"))}
                      className="px-2 py-0.5 rounded border border-cf-accent/40 text-cf-accent hover:bg-cf-moss/40"
                    >
                      {previewVariant === "cleaned" ? "Viewing: Cleaned" : "View Bubble-Cleaned"}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setShowSplitGuide((v) => !v);
                      setShowCropBox(false);
                    }}
                    className="px-2 py-0.5 rounded border border-cf-border hover:border-cf-accent/50 inline-flex items-center gap-1"
                  >
                    <Scissors className="w-3 h-3" /> Split
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setShowCropBox((v) => !v);
                      setShowSplitGuide(false);
                    }}
                    className="px-2 py-0.5 rounded border border-cf-border hover:border-cf-accent/50 inline-flex items-center gap-1"
                  >
                    <Crop className="w-3 h-3" /> Crop
                  </button>
                  <button
                    type="button"
                    onClick={handleAutoFrameAll}
                    disabled={framing || saving || isBusy || keptCount === 0}
                    title={`Auto-crop all kept panels to ${job.settings.aspect_ratio} (zero black sides)`}
                    className="px-2 py-0.5 rounded border border-cf-accent/45 bg-cf-moss/35 text-cf-accent hover:bg-cf-moss/60 inline-flex items-center gap-1 disabled:opacity-40"
                  >
                    {framing ? <Loader2 className="w-3 h-3 animate-spin" /> : <Maximize2 className="w-3 h-3" />}
                    Auto-Fit {job.settings.aspect_ratio}
                  </button>
                </div>
              </div>

              {showSplitGuide && (
                <div className="p-2.5 rounded-xl bg-cf-deep border border-cf-border space-y-2 text-xs">
                  <div className="flex items-center justify-between font-mono text-[11px]">
                    <span>Split height: {Math.round(splitRatio * 100)}%</span>
                    <Button size="sm" onClick={handleSplitSelected} disabled={saving}>
                      Apply Split
                    </Button>
                  </div>
                  <input
                    type="range"
                    min={0.15}
                    max={0.85}
                    step={0.01}
                    value={splitRatio}
                    onChange={(e) => setSplitRatio(Number(e.target.value))}
                    className="w-full accent-[#c1fb79]"
                  />
                </div>
              )}

              {showCropBox && (
                <div className="p-2.5 rounded-xl bg-cf-deep border border-cf-border space-y-2 text-xs">
                  <div className="grid grid-cols-4 gap-1.5">
                    <div>
                      <label className="text-[10px] font-mono text-cf-dim">X</label>
                      <input
                        type="number"
                        value={cropRect.x}
                        onChange={(e) => setCropRect({ ...cropRect, x: Math.max(0, Number(e.target.value) || 0) })}
                        className="cf-input py-1 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-[10px] font-mono text-cf-dim">Y</label>
                      <input
                        type="number"
                        value={cropRect.y}
                        onChange={(e) => setCropRect({ ...cropRect, y: Math.max(0, Number(e.target.value) || 0) })}
                        className="cf-input py-1 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-[10px] font-mono text-cf-dim">W</label>
                      <input
                        type="number"
                        value={cropRect.width}
                        onChange={(e) => setCropRect({ ...cropRect, width: Math.max(40, Number(e.target.value) || 40) })}
                        className="cf-input py-1 text-xs"
                      />
                    </div>
                    <div>
                      <label className="text-[10px] font-mono text-cf-dim">H</label>
                      <input
                        type="number"
                        value={cropRect.height}
                        onChange={(e) => setCropRect({ ...cropRect, height: Math.max(40, Number(e.target.value) || 40) })}
                        className="cf-input py-1 text-xs"
                      />
                    </div>
                  </div>
                  <Button size="sm" onClick={handleCropSelected} disabled={saving} className="w-full">
                    Apply Crop ({cropRect.width}×{cropRect.height})
                  </Button>
                </div>
              )}
            </div>
          )}
        </Card>

        {/* RIGHT: Setup, Story, Script & Render Tabs (5 columns for comfortable alignment) */}
        <div ref={rightPanelRef} className="lg:col-span-5">
        <Card className="p-4 space-y-4 lg:min-h-[710px]">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1 p-1 rounded-xl bg-cf-deep border border-cf-border">
            {PHASE_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setRightTab(t.id)}
                className={`px-2 py-1.5 rounded-lg text-xs font-medium text-center transition ${
                  rightTab === t.id
                    ? "bg-cf-raised text-cf-accent border border-cf-accent/40 shadow-sm"
                    : "text-cf-muted hover:text-cf-text"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {rightTab === "attribution" ? (
            <div className="space-y-3 text-xs">
              <div className="space-y-2">
                <div className="font-bold text-cf-text">Optional Heavy Panel Processing</div>
                <label className="flex items-center gap-2 p-2.5 rounded-xl bg-cf-deep border border-cf-border cursor-pointer">
                  <input
                    type="checkbox"
                    checked={job.settings.enable_upscale}
                    onChange={(e) =>
                      savePanelMutation({
                        settings: { ...job.settings, enable_upscale: e.target.checked },
                      })
                    }
                    className="accent-[#c1fb79]"
                  />
                  <span>Local AI Upscaling (Phase 2)</span>
                </label>
                <label className="flex items-center gap-2 p-2.5 rounded-xl bg-cf-deep border border-cf-border cursor-pointer">
                  <input
                    type="checkbox"
                    checked={job.settings.enable_bubble_removal}
                    onChange={(e) =>
                      savePanelMutation({
                        settings: { ...job.settings, enable_bubble_removal: e.target.checked },
                      })
                    }
                    className="accent-[#c1fb79]"
                  />
                  <span>Bubble Text Removal (Phase 2)</span>
                </label>
              </div>

              <div className="space-y-2 pt-2 border-t border-cf-border/70">
                <div className="font-bold text-cf-text">Source Attribution (Carried to post.txt)</div>
                <input
                  type="text"
                  value={attr.title}
                  onChange={(e) => setAttr((p) => ({ ...p, title: e.target.value }))}
                  placeholder="Series / Manhwa Title"
                  className="cf-input text-xs"
                />
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    value={attr.chapter}
                    onChange={(e) => setAttr((p) => ({ ...p, chapter: e.target.value }))}
                    placeholder="Chapter (e.g. Ch. 1)"
                    className="cf-input text-xs"
                  />
                  <input
                    type="text"
                    value={attr.creator}
                    onChange={(e) => setAttr((p) => ({ ...p, creator: e.target.value }))}
                    placeholder="Creator / Author"
                    className="cf-input text-xs"
                  />
                </div>
                <input
                  type="url"
                  value={attr.link}
                  onChange={(e) => setAttr((p) => ({ ...p, link: e.target.value }))}
                  placeholder="Original Source URL"
                  className="cf-input text-xs"
                />
                <Button
                  size="sm"
                  onClick={() => savePanelMutation({ source_attribution: attr })}
                  disabled={saving}
                  className="w-full"
                >
                  <Save className="w-3.5 h-3.5" />
                  Save Attribution
                </Button>
              </div>

              <div className="p-3 rounded-xl bg-cf-deep/80 border border-cf-border text-[11px] text-cf-muted leading-relaxed">
                <strong className="text-cf-text">Publishing note:</strong> Use only material you have permission to adapt. Crediting the source alone does not grant copyright permission.
              </div>

              {job.panels.length > 0 && (
                <div className="cf-step-footer">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={isBusy}
                    onClick={handleSlicePanels}
                  >
                    <Scissors className="w-3.5 h-3.5" />
                    {job.panels_sliced ? "Re-Slice Panels" : "1. Slice & Auto-Fit"}
                  </Button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => (!job.panels_sliced ? handleSlicePanels() : handleAnalyzeStory())}
                    className="cf-cta-next flex-1"
                  >
                    <span>
                      {!job.panels_sliced
                        ? "Next: Slice & Shorts-Fit Panels"
                        : "Next: Analyze Story (OCR + Nemotron)"}
                    </span>
                    <ArrowRight className="w-4 h-4" />
                  </button>
                </div>
              )}
            </div>
          ) : rightTab === "story" ? (
            <StoryAnalysisPanel
              analysis={analysisDoc}
              story={storyDoc}
              seriesBible={seriesBible}
              selectedPanelId={selectedPanel?.id || null}
              saving={savingStory}
              analyzing={isBusy}
              onSelectPanel={(pid) => setSelectedPanelId(pid)}
              onRunAnalyze={handleAnalyzeStory}
              onSaveStory={handleSaveStoryEdits}
              onNextStep={handleQuickGenerateScript}
              nextStepLabel={
                job.has_script
                  ? "Next: Open Script & Voice Studio"
                  : "Next: Generate Script & 4 Hooks"
              }
            />
          ) : rightTab === "script" ? (
            <ScriptVoicePanel
              job={job}
              story={storyDoc}
              script={scriptDoc}
              selectedPanelId={selectedPanel?.id || null}
              busy={isBusy}
              onSelectPanel={(pid) => setSelectedPanelId(pid)}
              onScriptChange={(next) => setScriptDoc(next)}
              onJobUpdate={(nextJob) => setJob(nextJob)}
              onNextStep={() => setRightTab("export")}
            />
          ) : (
            <RenderEffectsPanel
              job={job}
              script={scriptDoc}
              timeline={timelineDoc}
              warnings={retentionWarnings}
              selectedPanelId={selectedPanel?.id || null}
              busy={isBusy}
              onTimelineChange={(tl, warns) => {
                setTimelineDoc(tl);
                setRetentionWarnings(warns);
              }}
              onJobUpdate={(nextJob) => setJob(nextJob)}
              onOpenSendToPhone={(videoUrl) => {
                const out = job.render_outputs;
                setSendPhoneTarget({
                  jobId: job.job_id,
                  clipIndex: 0,
                  title: job.source_attribution.title || job.name,
                  defaultCaption: out?.post_pack?.post_txt || out?.post_pack?.description || "",
                  videoUrlOverride: videoUrl,
                  coverUrlOverride: out?.cover_path
                    ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                    : null,
                  postPackText: out?.post_pack?.post_txt || "",
                  sourceStudio: "Studio 3",
                });
              }}
              onOpenYouTube={(videoUrl) => {
                const out = job.render_outputs;
                setYoutubeTarget({
                  jobId: job.job_id,
                  clipIndex: 0,
                  title: job.source_attribution.title || job.name,
                  defaultCaption: out?.post_pack?.post_txt || out?.post_pack?.description || "",
                  videoUrlOverride: videoUrl,
                  coverUrlOverride: out?.cover_path
                    ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                    : null,
                  postPackText: out?.post_pack?.post_txt || "",
                  sourceStudio: "Studio 3",
                });
              }}
            />
          )}
        </Card>
        </div>
      </div>

      {/* Bottom 5-Track Visual Timeline (Panels, Voice, Captions, Music, SFX) + Send to Phone */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-cf-muted">
            <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0" />
            <span>
              <strong className="text-cf-text">Timeline &amp; Export:</strong> {keptCount} active panels ·{" "}
              {job.has_render && job.render_outputs?.final_mp4
                ? `Exported ${job.render_outputs.width}×${job.render_outputs.height} MP4 (${job.render_outputs.duration}s)`
                : timelineDoc
                ? `${timelineDoc.clips.length} cuts compiled (${timelineDoc.duration.toFixed(1)}s)`
                : job.has_audio
                ? "Audio ready — open Effects & Export to build timeline & render"
                : "Follow Next Steps above to prepare audio & video"}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={isBusy}
              onClick={workflowNext.action}
              className="py-2 px-4 rounded-xl bg-gradient-to-r from-[#c1fb79] to-[#72f5a8] text-[#08130c] font-bold text-xs flex items-center gap-2 shadow-[0_0_24px_-6px_rgba(193,251,121,0.75)] hover:brightness-105 disabled:opacity-45 transition"
            >
              <span>{workflowNext.cta}</span>
              <ArrowRight className="w-4 h-4" />
            </button>
            <Button
              size="sm"
              variant="secondary"
              disabled={!job.render_outputs?.final_mp4 && !job.render_outputs?.preview_mp4}
              onClick={() => {
                const out = job.render_outputs;
                const mp4 = out?.final_mp4 || out?.preview_mp4;
                if (!mp4 || !out) return;
                setSendPhoneTarget({
                  jobId: job.job_id,
                  clipIndex: 0,
                  title: job.source_attribution.title || job.name,
                  defaultCaption: out.post_pack?.post_txt || out.post_pack?.description || "",
                  videoUrlOverride: api.getStudio3OutputUrl(job.job_id, mp4, out.rendered_at),
                  coverUrlOverride: out.cover_path
                    ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                    : null,
                  postPackText: out.post_pack?.post_txt || "",
                  sourceStudio: "Studio 3",
                });
              }}
            >
              <Smartphone className="w-3.5 h-3.5" />
              Send to Phone
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={!job.render_outputs?.final_mp4 && !job.render_outputs?.preview_mp4}
              onClick={() => {
                const out = job.render_outputs;
                const mp4 = out?.final_mp4 || out?.preview_mp4;
                if (!mp4 || !out) return;
                setYoutubeTarget({
                  jobId: job.job_id,
                  clipIndex: 0,
                  title: job.source_attribution.title || job.name,
                  defaultCaption: out.post_pack?.post_txt || out.post_pack?.description || "",
                  videoUrlOverride: api.getStudio3OutputUrl(job.job_id, mp4, out.rendered_at),
                  coverUrlOverride: out.cover_path
                    ? api.getStudio3OutputUrl(job.job_id, out.cover_path, out.rendered_at)
                    : null,
                  postPackText: out.post_pack?.post_txt || "",
                  sourceStudio: "Studio 3",
                });
              }}
            >
              <Youtube className="w-3.5 h-3.5 text-red-400" />
              YouTube
            </Button>
          </div>
        </div>

        {timelineDoc && timelineDoc.clips.length > 0 && (
          <div className="space-y-2 pt-3 border-t border-cf-border/70 text-xs">
            <div className="flex items-center gap-2.5">
              <span className="w-20 text-[11px] font-medium text-cf-dim shrink-0">Panels</span>
              <div className="flex-1 flex gap-0.5 overflow-x-auto pb-0.5">
                {timelineDoc.clips.map((cl) => {
                  const isClipSelected = activeClipId
                    ? activeClipId === cl.id
                    : selectedPanel?.id === cl.panel_id;
                  return (
                    <button
                      key={cl.id}
                      type="button"
                      onClick={() => {
                        setActiveClipId(cl.id);
                        setSelectedPanelId(cl.panel_id);
                      }}
                      style={{ flexGrow: Math.max(1, Math.round(cl.duration * 10)) }}
                      title={`${cl.panel_id} · ${cl.duration.toFixed(1)}s · ${cl.motion} (${cl.transition_in})`}
                      className={`px-1.5 py-1 rounded border text-left truncate transition ${
                        isClipSelected
                          ? "border-cf-accent bg-cf-moss/50 text-cf-accent"
                          : "border-cf-border bg-cf-deep text-cf-muted hover:text-cf-text"
                      }`}
                    >
                      {cl.panel_id} · {cl.transition_in.replace("_", " ")}
                    </button>
                  );
                })}
              </div>
            </div>
            {(() => {
              const editClip =
                timelineDoc.clips.find((c) => c.id === activeClipId) ||
                timelineDoc.clips.find((c) => c.panel_id === selectedPanel?.id) ||
                timelineDoc.clips[0];
              if (!editClip) return null;
              const updateClipAttr = async (
                patch: Partial<Pick<typeof editClip, "transition_in" | "motion" | "vfx">>
              ) => {
                if (!job) return;
                const nextTl: Studio3TimelineEdit = {
                  ...timelineDoc,
                  clips: timelineDoc.clips.map((c) => (c.id === editClip.id ? { ...c, ...patch } : c)),
                };
                setTimelineDoc(nextTl);
                setSavingTimeline(true);
                try {
                  const res = await api.saveStudio3Timeline(job.job_id, nextTl);
                  setTimelineDoc(res.timeline);
                  setRetentionWarnings(res.retention_warnings || []);
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : "Could not save clip transition");
                } finally {
                  setSavingTimeline(false);
                }
              };
              return (
                <div className="flex flex-wrap items-center gap-2 p-2 rounded-xl bg-cf-deep/90 border border-cf-border">
                  <span className="text-[10px] font-mono text-cf-accent font-bold shrink-0">
                    CUT {editClip.panel_id} ({editClip.duration.toFixed(1)}s)
                  </span>
                  <label className="flex items-center gap-1.5 text-[10px] text-cf-muted">
                    <span>Transition In:</span>
                    <select
                      disabled={savingTimeline || isBusy}
                      value={editClip.transition_in}
                      onChange={(e) =>
                        updateClipAttr({ transition_in: e.target.value as Studio3TransitionEffect })
                      }
                      className="cf-input py-0.5 px-2 text-[11px]"
                    >
                      {STUDIO3_TRANSITION_OPTIONS.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5 text-[10px] text-cf-muted">
                    <span>Motion:</span>
                    <select
                      disabled={savingTimeline || isBusy}
                      value={editClip.motion}
                      onChange={(e) =>
                        updateClipAttr({ motion: e.target.value as Studio3MotionEffect })
                      }
                      className="cf-input py-0.5 px-2 text-[11px]"
                    >
                      {STUDIO3_MOTION_OPTIONS.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5 text-[10px] text-cf-muted">
                    <span>VFX:</span>
                    <select
                      disabled={savingTimeline || isBusy}
                      value={editClip.vfx}
                      onChange={(e) =>
                        updateClipAttr({ vfx: e.target.value as Studio3VfxOverlay })
                      }
                      className="cf-input py-0.5 px-2 text-[11px]"
                    >
                      {STUDIO3_VFX_OPTIONS.map((opt) => (
                        <option key={opt.id} value={opt.id}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  {savingTimeline && <Loader2 className="w-3 h-3 animate-spin text-cf-accent" />}
                </div>
              );
            })()}
            <div className="flex items-center gap-2.5">
              <span className="w-20 text-[11px] font-medium text-cf-dim shrink-0">Voice</span>
              <div className="flex-1 px-2.5 py-1.5 rounded-lg bg-sky-950/35 border border-sky-500/30 text-sky-200 truncate text-[11px]">
                {scriptDoc?.lines.length || 0} voice beats · {timelineDoc.caption_config.style} captions ({timelineDoc.duration.toFixed(1)}s)
              </div>
            </div>
            <div className="flex items-center gap-2.5">
              <span className="w-20 text-[11px] font-medium text-cf-dim shrink-0">Music &amp; SFX</span>
              <div className="flex-1 px-2.5 py-1.5 rounded-lg bg-purple-950/30 border border-purple-500/30 text-purple-200 truncate text-[11px]">
                BGM: {timelineDoc.music.track_id} ({timelineDoc.music.license_source}) · {timelineDoc.sfx_cues.length} emotion SFX cues
              </div>
            </div>
          </div>
        )}
      </Card>
        </>
      )}

      {sendPhoneTarget && (
        <SendToPhoneModal
          target={sendPhoneTarget}
          onClose={() => setSendPhoneTarget(null)}
        />
      )}
      {youtubeTarget && (
        <YouTubePostModal
          target={youtubeTarget}
          onClose={() => setYoutubeTarget(null)}
        />
      )}

      <ScrollControls />

      <PanelGalleryModal
        open={showGallery}
        jobId={job.job_id}
        panels={job.panels}
        visiblePanels={visiblePanels}
        selectedPanelId={selectedPanel?.id || null}
        showExcluded={showExcluded}
        saving={saving}
        onToggleShowExcluded={() => setShowExcluded((v) => !v)}
        onSelectPanel={(pid) => setSelectedPanelId(pid)}
        onMovePanel={movePanel}
        onToggleHero={toggleHero}
        onToggleKeep={toggleKeep}
        onMergeWithNext={handleMergeWithNext}
        onDeletePanel={handleDeletePanel}
        undoCount={deleteUndoStack.length}
        redoCount={deleteRedoStack.length}
        trashCount={trashCount}
        onUndoDelete={handleUndoDelete}
        onRedoDelete={handleRedoDelete}
        onOpenTrash={() => setShowTrashBin(true)}
        onClose={() => setShowGallery(false)}
      />

      <PanelTrashBinModal
        open={showTrashBin}
        jobId={job.job_id}
        items={job.deleted_panels || []}
        busy={saving}
        onRestore={handleRestorePanel}
        onPurgeOne={(pid) => handlePurgeTrash(pid)}
        onEmptyBin={() => handlePurgeTrash(undefined)}
        onClose={() => setShowTrashBin(false)}
      />
    </div>
  );
}
