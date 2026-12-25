"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  Eye,
  EyeOff,
  Film,
  GripVertical,
  Loader2,
  Maximize2,
  Mic,
  Play,
  RefreshCw,
  ScanText,
  Scissors,
  Share2,
  Shuffle,
  Smartphone,
  Sparkles,
  Square,
  Undo2,
  Volume2,
  Wand2,
  X,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import { getBrandKit } from "@/lib/brandKit";
import { CACHE_KEYS, cacheGet, cacheSet } from "@/lib/workspaceCache";
import { shareVideoNative } from "@/lib/youtubeUpload";
import { SmartDownloadButton } from "@/components/studio/SmartDownloadButton";
import { TunnelImage } from "@/components/ui/TunnelImage";
import { TunnelVideo } from "@/components/ui/TunnelMedia";
import { AndroidCaptionPreview } from "@/components/studio3/AndroidCaptionPreview";
import { FxTransitionLivePreview } from "@/components/studio3/FxTransitionLivePreview";
import { fetchTunnelBlob } from "@/lib/tunnelMedia";
import {
  clearStudio3Draft,
  loadSeriesGlossary,
  loadStudio3Draft,
  saveSeriesGlossary,
  saveStudio3Draft,
  Studio3DraftSnapshot,
} from "@/lib/studio3LocalStore";
import { CAPTION_STYLE_OPTIONS, getCaptionStyleMeta } from "@/lib/styles";
import {
  PickerEffectMode,
  PickerFitMode,
  PickerSelectionDocument,
  PickerSelectionItem,
  StripManifest,
  Studio3CaptionStyleMode,
  Studio3Job,
  Studio3Language,
  Studio3PanelRecord,
  Studio3PresetId,
  Studio3TransitionEffect,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useStudio } from "@/components/providers/StudioProvider";

interface PanelPickerWorkspaceProps {
  job: Studio3Job;
  onJobUpdate: (job: Studio3Job) => void;
  onOpenSendToPhone: (videoUrl: string) => void;
  onOpenYouTube?: (videoUrl: string) => void;
}

const FIT_MODES: { id: PickerFitMode; label: string }[] = [
  { id: "contain_blur", label: "Contain + Blur Fill (Default)" },
  { id: "fit_width", label: "Fit Width (Dark Bars)" },
  { id: "cover", label: "Cover (Full Fill)" },
  { id: "pan_down", label: "Pan Down (Tall Panel)" },
];

const PICKER_EFFECTS: { id: PickerEffectMode; label: string }[] = [
  { id: "none", label: "None" },
  { id: "zoom_in", label: "Zoom In" },
  { id: "zoom_out", label: "Zoom Out" },
  { id: "pop", label: "Pop In" },
  { id: "fade", label: "Fade In" },
  { id: "shake", label: "Impact Shake" },
];

const PICKER_TRANSITIONS: { id: Studio3TransitionEffect; label: string }[] = [
  { id: "cut", label: "Hard Cut" },
  { id: "fade", label: "Crossfade" },
  { id: "fade_fast", label: "Fast Fade" },
  { id: "cross_dissolve", label: "Smooth Dissolve" },
  { id: "blur_dissolve", label: "Blur Dissolve" },
  { id: "dip_black", label: "Dip to Black" },
  { id: "flash", label: "White Flash" },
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
  { id: "slash_wipe", label: "Vertical Slash" },
  { id: "sword_slash", label: "Sword Slash" },
  { id: "diag_wipe", label: "Diagonal Wipe" },
  { id: "circle_wipe", label: "Circle Iris Open" },
  { id: "circle_close", label: "Circle Iris Close" },
  { id: "spin", label: "Radial Spin" },
  { id: "glitch", label: "Glitch" },
  { id: "rgb_split", label: "RGB Split" },
  { id: "split_open", label: "Split Screen Open" },
  { id: "curtain", label: "Stage Curtain" },
  { id: "blinds", label: "Venetian Blinds" },
  { id: "pixel_dissolve", label: "Pixel Dissolve" },
  { id: "shatter_tx", label: "Diamond Shatter" },
  { id: "ink_wipe", label: "Ink Splatter Wipe" },
  { id: "page_turn", label: "Comic Page Turn" },
  { id: "film_burn", label: "Film Burn" },
  { id: "light_leak", label: "Light Leak Wipe" },
  { id: "shake_cut", label: "Shake Cut" },
  { id: "squeeze_h", label: "Horizontal Squeeze" },
  { id: "wind_left", label: "Wind Gust Sweep" },
];

const PICKER_CAPTION_FONTS = [
  "Arial Black",
  "Impact",
  "Segoe UI Black",
  "Segoe UI",
  "Arial",
  "Trebuchet MS",
  "Georgia",
  "Consolas",
] as const;

const RANDOM_EFFECT_POOL: PickerEffectMode[] = ["zoom_in", "zoom_out", "pop", "fade", "shake"];
const RANDOM_TRANSITION_POOL: Studio3TransitionEffect[] = PICKER_TRANSITIONS
  .filter((t) => t.id !== "cut")
  .map((t) => t.id);

function pickNonRepeating<T>(pool: readonly T[], avoid: T | null | undefined): T {
  const candidates = pool.filter((x) => x !== avoid);
  const usable = candidates.length > 0 ? candidates : pool;
  return usable[Math.floor(Math.random() * usable.length)];
}

export function PanelPickerWorkspace({
  job,
  onJobUpdate,
  onOpenSendToPhone,
  onOpenYouTube,
}: PanelPickerWorkspaceProps) {
  const { toast } = useStudio();

  const [panels, setPanels] = useState<Studio3PanelRecord[]>(job.panels || []);
  const [ocrDone, setOcrDone] = useState(0);
  const [ocrTotal, setOcrTotal] = useState(job.panels.length);
  const [ocrRunning, setOcrRunning] = useState(false);
  const [selection, setSelection] = useState<PickerSelectionDocument | null>(null);
  const [slots, setSlots] = useState<{ start_s: number; duration_s: number }[]>([]);
  const [estimatedDur, setEstimatedDur] = useState(0);

  const [pickerViewMode, setPickerViewMode] = useState<"free" | "strip" | "panels" | "selected">("free");
  const [selectedModalIdx, setSelectedModalIdx] = useState<number | null>(null);
  const [stripManifest, setStripManifest] = useState<StripManifest | null>(null);
  const [loadingStrip, setLoadingStrip] = useState(false);
  const [freeSpanText, setFreeSpanText] = useState<string>("Scroll across any seam");
  const [stripWindow, setStripWindow] = useState<{ yStart: number; yEnd: number }>({
    yStart: 0,
    yEnd: 1422,
  });
  const [trimTopPct, setTrimTopPct] = useState(0);
  const [trimBottomPct, setTrimBottomPct] = useState(0);
  const [snappingStrip, setSnappingStrip] = useState(false);
  const [capturing, setCapturing] = useState(false);

  const [currentIdx, setCurrentIdx] = useState(0);
  const [hideIgnored, setHideIgnored] = useState(true);
  const [jumpInput, setJumpInput] = useState("");
  const [activeItemPanelId, setActiveItemPanelId] = useState<string | null>(null);
  const [dragItemIdx, setDragItemIdx] = useState<number | null>(null);
  const [undoHistory, setUndoHistory] = useState<PickerSelectionItem[][]>([]);
  const [autoRandomizeFx, setAutoRandomizeFx] = useState<boolean>(false);

  // AI Auto-Pick Best Panels (Continuous Strip) state
  const [showAutoPick, setShowAutoPick] = useState(false);
  const [autoPickCount, setAutoPickCount] = useState(8);
  const [autoPickFocus, setAutoPickFocus] = useState<"balanced" | "characters" | "action" | "artwork">("balanced");
  const [autoPickReplace, setAutoPickReplace] = useState(true);
  const [autoPickNoRepeat, setAutoPickNoRepeat] = useState(true);
  const [autoPickVision, setAutoPickVision] = useState(false);
  const [autoPickRandFx, setAutoPickRandFx] = useState(false);
  const [autoPickCover, setAutoPickCover] = useState(true);
  const [autoPickPrompt, setAutoPickPrompt] = useState("");
  const [autoPicking, setAutoPicking] = useState(false);
  const [swappingPid, setSwappingPid] = useState<string | null>(null);
  const [swapPickerPid, setSwapPickerPid] = useState<string | null>(null);
  const [swapPreviewUrls, setSwapPreviewUrls] = useState<Record<string, string>>({});
  const [loadingSwapPreviews, setLoadingSwapPreviews] = useState(false);
  const [autoCasting, setAutoCasting] = useState(false);
  const [autoPickReasons, setAutoPickReasons] = useState<
    Record<
      string,
      {
        score: number;
        reason: string;
        runner_ups?: { y_start: number; y_end: number; score: number; reason: string }[];
      }
    >
  >({});

  // Bulk Apply Filter / Effect / Transition / Duration to multiple selected panels
  const [showBulkPanel, setShowBulkPanel] = useState(false);
  const [bulkTargets, setBulkTargets] = useState<string[]>([]);
  const [bulkFit, setBulkFit] = useState<"" | PickerFitMode>("");
  const [bulkEffect, setBulkEffect] = useState<"" | PickerEffectMode>("");
  const [bulkTransition, setBulkTransition] = useState<"" | Studio3TransitionEffect>("");
  const [bulkDuration, setBulkDuration] = useState<string>("");
  const [bulkEmotion, setBulkEmotion] = useState<string>("");
  const [bulkApplying, setBulkApplying] = useState(false);

  const [narrating, setNarrating] = useState(false);
  const [regenPid, setRegenPid] = useState<string | null>(null);
  const [lineHints, setLineHints] = useState<Record<string, string>>({});
  const [voicing, setVoicing] = useState(false);
  const [renderingMode, setRenderingMode] = useState<"preview" | "final" | null>(null);
  const [savingOcr, setSavingOcr] = useState(false);
  const [voices, setVoices] = useState<{ id: string; name: string; gender: string; tone_hint?: string }[]>([]);
  const [engines, setEngines] = useState<{ id: string; name: string; state: string }[]>([]);
  const [previewingVoice, setPreviewingVoice] = useState(false);
  const voicePreviewAudioRef = useRef<HTMLAudioElement | null>(null);

  // In-browser synced reel preview player
  const [browserPlaying, setBrowserPlaying] = useState(false);
  const [playIndex, setPlayIndex] = useState(0);
  const browserAudioRef = useRef<HTMLAudioElement | null>(null);
  const browserTimerRef = useRef<number | null>(null);

  const frameScrollRef = useRef<HTMLDivElement | null>(null);
  const panelElRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const touchStartRef = useRef<{ x: number; y: number; time: number } | null>(null);
  const lastTapRef = useRef<number>(0);

  const [showOcrOrder, setShowOcrOrder] = useState(false);
  const [showSafeZone, setShowSafeZone] = useState(false);
  const [gradeSplitPct, setGradeSplitPct] = useState(50);
  const [showFloatingBar, setShowFloatingBar] = useState(false);
  const [recoverableDraft, setRecoverableDraft] = useState<Studio3DraftSnapshot | null>(null);
  const [sharingPack, setSharingPack] = useState(false);
  const [pronTerm, setPronTerm] = useState("");
  const [pronSpoken, setPronSpoken] = useState("");

  const seriesKeyTitle = job.source_attribution?.title || job.name || "";

  // Show compact floating preview bar on mobile when user scrolls past the 9:16 picker
  useEffect(() => {
    const onWinScroll = () => setShowFloatingBar(window.scrollY > 560);
    window.addEventListener("scroll", onWinScroll, { passive: true });
    onWinScroll();
    return () => window.removeEventListener("scroll", onWinScroll);
  }, []);

  // Load series-wide character glossary & detect local draft on initial selection hydration
  const draftCheckedRef = useRef(false);
  useEffect(() => {
    if (!selection || draftCheckedRef.current) return;
    draftCheckedRef.current = true;
    const savedGlossary = loadSeriesGlossary(seriesKeyTitle);
    if (savedGlossary && !(selection.character_names || "").trim()) {
      setSelection((prev) => (prev ? { ...prev, character_names: savedGlossary } : prev));
    }
    const existingDraft = loadStudio3Draft(job.job_id);
    if (existingDraft) {
      const hasEdits = Object.entries(existingDraft.narrations || {}).some(([pid, txt]) => {
        const cur = selection.items.find((it) => it.panel_id === pid);
        return cur && cur.narration_text !== txt && txt.trim().length > 0;
      });
      if (hasEdits) {
        setRecoverableDraft(existingDraft);
      }
    }
  }, [selection, job.job_id, seriesKeyTitle]);

  // Autosave Studio 3 narration/glossary draft locally (debounced)
  useEffect(() => {
    if (!selection) return;
    const timer = window.setTimeout(() => {
      const narrations: Record<string, string> = {};
      for (const it of selection.items) {
        if (it.narration_text) narrations[it.panel_id] = it.narration_text;
      }
      saveStudio3Draft(job.job_id, {
        characterNames: selection.character_names || "",
        customInstruction: selection.custom_instruction || "",
        narrations,
      });
      // Full structured snapshot in IndexedDB (handles large chapters on phone & PC)
      cacheSet(CACHE_KEYS.studio3Selection(job.job_id), {
        selection,
        slots,
        estimatedDur,
      });
    }, 650);
    return () => window.clearTimeout(timer);
  }, [selection, slots, estimatedDur, job.job_id]);

  const visiblePanels = useMemo(
    () =>
      panels.filter(
        (p) => !p.is_strip_capture && (!hideIgnored || (!p.ignored && !p.is_blank_or_cut))
      ),
    [panels, hideIgnored]
  );

  const loadStrip = useCallback(
    async (forceRebuild = false) => {
      setLoadingStrip(true);
      try {
        const st = forceRebuild
          ? await api.rebuildStudio3Strip(job.job_id)
          : await api.getStudio3StripManifest(job.job_id);
        setStripManifest(st);
        const initH = Math.min(st.total_height, Math.round(st.canonical_width * (16 / 9)));
        setStripWindow({ yStart: 0, yEnd: Math.max(100, initH) });
      } catch {
        setStripManifest(null);
      } finally {
        setLoadingStrip(false);
      }
    },
    [job.job_id]
  );

  const loadPickerState = useCallback(async () => {
    // 1. Hydrate instantly from persistent IndexedDB snapshot so disconnects never blank the studio
    const [cachedSel, cachedPanels] = await Promise.all([
      cacheGet<{ selection: PickerSelectionDocument; slots: { start_s: number; duration_s: number }[]; estimatedDur: number }>(
        CACHE_KEYS.studio3Selection(job.job_id)
      ),
      cacheGet<Studio3PanelRecord[]>(CACHE_KEYS.studio3Panels(job.job_id)),
    ]);
    if (cachedPanels?.value?.length) {
      setPanels((prev) => (prev.length > 0 ? prev : cachedPanels.value));
    }
    if (cachedSel?.value?.selection) {
      setSelection((prev) => prev || cachedSel.value.selection);
      setSlots((prev) => (prev.length > 0 ? prev : cachedSel.value.slots || []));
      setEstimatedDur((prev) => (prev > 0 ? prev : cachedSel.value.estimatedDur || 0));
    }

    // 2. Refresh live from GPU backend when reachable & merge cleanly
    try {
      const res = await api.getStudio3PickerPanels(job.job_id);
      const nextPanels = res.panels || [];
      setPanels(nextPanels);
      cacheSet(CACHE_KEYS.studio3Panels(job.job_id), nextPanels);
      setOcrDone(res.ocr_done);
      setOcrTotal(res.ocr_total);
      setOcrRunning(res.ocr_running);

      const serverItems = res.selection?.items || [];
      const cachedItems = cachedSel?.value?.selection?.items || [];
      // If GPU restarted and lost selection while device cache still has user cuts, keep cached & prompt/sync!
      if (serverItems.length === 0 && cachedItems.length > 0) {
        setSelection(cachedSel!.value.selection);
        setSlots(cachedSel!.value.slots || []);
        setEstimatedDur(cachedSel!.value.estimatedDur || 0);
        toast.info("Restored your saved Studio 3 selections from device cache.");
      } else {
        setSelection(res.selection);
        setSlots(res.slots || []);
        setEstimatedDur(res.estimated_duration_s || 0);
        cacheSet(CACHE_KEYS.studio3Selection(job.job_id), {
          selection: res.selection,
          slots: res.slots || [],
          estimatedDur: res.estimated_duration_s || 0,
        });
      }
      if ((res.selection?.items?.length || 0) > 0) {
        setActiveItemPanelId((prev) => prev || res.selection.items[0].panel_id);
      }
    } catch {
      setPanels((prev) => (prev.length > 0 ? prev : cachedPanels?.value || job.panels || []));
    }
    // Intentionally scoped to job_id so clicking panels never triggers refetch loops
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.job_id]);

  useEffect(() => {
    loadPickerState();
    const onReconnect = () => {
      loadPickerState();
    };
    window.addEventListener("clipcat:backend-reconnected", onReconnect);
    return () => window.removeEventListener("clipcat:backend-reconnected", onReconnect);
  }, [loadPickerState]);

  // Only stitch the full Continuous Strip on-demand when the user actually opens the Continuous Strip tab
  useEffect(() => {
    if (pickerViewMode === "strip" && !stripManifest && !loadingStrip) {
      loadStrip(false);
    }
  }, [pickerViewMode, stripManifest, loadingStrip, loadStrip]);

  // Poll OCR progress while background OCR is running
  useEffect(() => {
    if (!ocrRunning && ocrDone >= ocrTotal) return;
    if (!ocrRunning && ocrTotal === 0) return;
    const iv = window.setInterval(() => {
      api
        .getStudio3PickerPanels(job.job_id)
        .then((res) => {
          setPanels(res.panels || []);
          setOcrDone(res.ocr_done);
          setOcrTotal(res.ocr_total);
          setOcrRunning(res.ocr_running);
        })
        .catch(() => {});
    }, 2500);
    return () => window.clearInterval(iv);
  }, [job.job_id, ocrRunning, ocrDone, ocrTotal]);

  useEffect(() => {
    const lang = selection?.language || job.settings.language || "en";
    api
      .getStudio3Voices(lang)
      .then((res) => {
        const list = (res.voices || []).map((v) => ({
          id: v.id,
          name: v.name,
          gender: v.gender,
          tone_hint: (v as { tone_hint?: string }).tone_hint,
        }));
        setVoices(list);
        setEngines((res.engines || []).map((e) => ({ id: e.id, name: e.name, state: e.state })));
      })
      .catch(() => {});
  }, [selection?.language, job.settings.language]);

  // Detect active panel inside the fixed 9:16 scrollable frame via IntersectionObserver
  useEffect(() => {
    const rootEl = frameScrollRef.current;
    if (!rootEl || visiblePanels.length === 0) return;

    const ratios = new Map<string, number>();
    const io = new IntersectionObserver(
      (entries) => {
        for (const ent of entries) {
          const pid = ent.target.getAttribute("data-pid");
          if (pid) ratios.set(pid, ent.intersectionRatio);
        }
        let bestPid = "";
        let bestRatio = -1;
        ratios.forEach((r, pid) => {
          if (r > bestRatio) {
            bestRatio = r;
            bestPid = pid;
          }
        });
        if (bestPid && bestRatio > 0.05) {
          const idx = visiblePanels.findIndex((p) => p.id === bestPid);
          if (idx >= 0) setCurrentIdx(idx);
        }
      },
      { root: rootEl, threshold: [0.05, 0.25, 0.5, 0.75, 0.95] }
    );

    visiblePanels.forEach((p) => {
      const node = panelElRefs.current[p.id];
      if (node) io.observe(node);
    });
    return () => io.disconnect();
  }, [visiblePanels, browserPlaying]);

  const currentPanel = visiblePanels[currentIdx] || null;
  const selectedIdsSet = useMemo(
    () => new Set((selection?.items || []).map((it) => it.panel_id)),
    [selection?.items]
  );

  const persistSelection = useCallback(
    async (nextItems: PickerSelectionItem[], patchSettings?: Partial<PickerSelectionDocument>) => {
      if (!selection) return;
      const prevItems = selection.items;
      setUndoHistory((h) => [...h.slice(-14), prevItems]);
      const optimistic: PickerSelectionDocument = {
        ...selection,
        ...(patchSettings || {}),
        items: nextItems.map((it, i) => ({ ...it, order: i })),
      };
      setSelection(optimistic);
      try {
        const res = await api.saveStudio3PickerSelection(job.job_id, {
          ...(patchSettings || {}),
          items: optimistic.items,
        });
        setSelection(res.selection);
        setSlots(res.slots || []);
        setEstimatedDur(res.estimated_duration_s || 0);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Could not autosave selection");
      }
    },
    [job.job_id, selection, toast]
  );

  const syncStripScrollWindow = useCallback(() => {
    const el = frameScrollRef.current;
    if (!el || !stripManifest || el.scrollHeight <= 0 || stripManifest.total_height <= 0) return;
    const scale = stripManifest.total_height / el.scrollHeight;
    const y0 = Math.max(0, Math.round(el.scrollTop * scale));
    const y1 = Math.min(
      stripManifest.total_height,
      Math.max(y0 + 120, Math.round((el.scrollTop + el.clientHeight) * scale))
    );
    setStripWindow({ yStart: y0, yEnd: y1 });
  }, [stripManifest]);

  const overlappingSlices = useMemo(() => {
    if (!stripManifest) return [];
    return stripManifest.raw_slices.filter(
      (sl) => sl.y_end > stripWindow.yStart && sl.y_start < stripWindow.yEnd
    );
  }, [stripManifest, stripWindow]);

  const scrollToPanelIndex = useCallback(
    (idx: number) => {
      const clamped = Math.max(0, Math.min(visiblePanels.length - 1, idx));
      const target = visiblePanels[clamped];
      if (!target) return;
      setCurrentIdx(clamped);
      if (pickerViewMode === "strip" && stripManifest && frameScrollRef.current) {
        const sl = stripManifest.raw_slices.find((s) => s.panel_id === target.id);
        if (sl && stripManifest.total_height > 0) {
          const pxTop = (sl.y_start / stripManifest.total_height) * frameScrollRef.current.scrollHeight;
          frameScrollRef.current.scrollTo({ top: pxTop, behavior: "smooth" });
          return;
        }
      }
      panelElRefs.current[target.id]?.scrollIntoView({ behavior: "smooth", block: "center" });
    },
    [visiblePanels, pickerViewMode, stripManifest]
  );

  const effStripRange = useMemo(() => {
    const span = Math.max(80, stripWindow.yEnd - stripWindow.yStart);
    const y0 = stripWindow.yStart + Math.round((span * trimTopPct) / 100);
    const y1 = Math.max(y0 + 60, stripWindow.yEnd - Math.round((span * trimBottomPct) / 100));
    return { yStart: y0, yEnd: y1 };
  }, [stripWindow, trimTopPct, trimBottomPct]);

  const handleSnapStripToGutter = useCallback(async () => {
    if (!stripManifest || snappingStrip) return;
    setSnappingStrip(true);
    try {
      const snapped = await api.snapStudio3StripViewport(
        job.job_id,
        effStripRange.yStart,
        effStripRange.yEnd
      );
      if (snapped.snapped_top || snapped.snapped_bottom) {
        const el = frameScrollRef.current;
        if (el && el.scrollHeight > 0 && stripManifest.total_height > 0) {
          const pxTop = (snapped.y_start / stripManifest.total_height) * el.scrollHeight;
          el.scrollTo({ top: pxTop, behavior: "smooth" });
        }
        setStripWindow({ yStart: snapped.y_start, yEnd: snapped.y_end });
        setTrimTopPct(0);
        setTrimBottomPct(0);
        toast.success(`Snapped cleanly to gutters (${snapped.y_start}–${snapped.y_end}px)`);
      } else {
        toast.info("No uniform horizontal gutter nearby — adjust trim sliders if needed.");
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not snap strip window");
    } finally {
      setSnappingStrip(false);
    }
  }, [stripManifest, snappingStrip, job.job_id, effStripRange, toast]);

  const computeFreeVisibleSlices = useCallback(() => {
    const container = frameScrollRef.current;
    if (!container) return [];
    const cRect = container.getBoundingClientRect();
    const viewTop = cRect.top + cRect.height * (trimTopPct / 100);
    const viewBottom = cRect.bottom - cRect.height * (trimBottomPct / 100);
    if (viewBottom <= viewTop + 4) return [];

    const found: { panel_id: string; orderIdx: number; y0_ratio: number; y1_ratio: number }[] = [];
    for (let i = 0; i < visiblePanels.length; i++) {
      const p = visiblePanels[i];
      const el = panelElRefs.current[p.id];
      if (!el) continue;
      const r = el.getBoundingClientRect();
      if (r.height <= 2 || r.bottom <= viewTop + 1 || r.top >= viewBottom - 1) continue;
      const y0_ratio = Math.max(0, Math.min(0.99, (viewTop - r.top) / r.height));
      const y1_ratio = Math.max(y0_ratio + 0.01, Math.min(1, (viewBottom - r.top) / r.height));
      found.push({ panel_id: p.id, orderIdx: i, y0_ratio, y1_ratio });
    }
    return found;
  }, [visiblePanels, trimTopPct, trimBottomPct]);

  const syncFreeScrollSpan = useCallback(() => {
    const found = computeFreeVisibleSlices();
    if (found.length === 0) {
      setFreeSpanText("Scroll across any seam");
      return;
    }
    const first = found[0].orderIdx + 1;
    const last = found[found.length - 1].orderIdx + 1;
    const label = first === last ? `Panel #${first}` : `Panels #${first}–#${last} (${found.length} slices)`;
    setFreeSpanText(label);
  }, [computeFreeVisibleSlices]);

  useEffect(() => {
    if (pickerViewMode === "free") {
      syncFreeScrollSpan();
    }
  }, [pickerViewMode, syncFreeScrollSpan, visiblePanels.length]);

  const handleToggleSelectCurrent = useCallback(async () => {
    if (pickerViewMode === "free") {
      if (capturing) return;
      const slices = computeFreeVisibleSlices();
      if (slices.length === 0) {
        toast.error("Scroll onto visible panels first before capturing.");
        return;
      }
      setCapturing(true);
      try {
        const res = await api.captureStudio3FreeSlices(
          job.job_id,
          slices.map((s) => ({
            panel_id: s.panel_id,
            y0_ratio: s.y0_ratio,
            y1_ratio: s.y1_ratio,
          }))
        );
        setPanels((prev) => [...prev, res.captured_panel]);
        if (autoRandomizeFx && res.selection.items.length > 0) {
          const itemsNow = res.selection.items;
          const prevIt = itemsNow.length >= 2 ? itemsNow[itemsNow.length - 2] : null;
          const nextEff = pickNonRepeating(RANDOM_EFFECT_POOL, prevIt?.effect);
          const nextTx = pickNonRepeating(RANDOM_TRANSITION_POOL, prevIt?.transition_in);
          const patched = await api.patchStudio3PickerSelectionItem(job.job_id, res.captured_panel.id, {
            effect: nextEff,
            transition_in: nextTx,
          });
          setSelection(patched.selection);
          setSlots(patched.slots || []);
          setEstimatedDur(patched.estimated_duration_s || 0);
        } else {
          setSelection(res.selection);
          setSlots(res.slots || []);
          setEstimatedDur(res.estimated_duration_s || 0);
        }
        setActiveItemPanelId(res.captured_panel.id);
        toast.success(
          slices.length > 1
            ? `Cropped & stitched ${slices.length} visible slices (${res.captured_panel.width}×${res.captured_panel.height})`
            : `Cropped visible 9:16 slice (${res.captured_panel.width}×${res.captured_panel.height})`
        );
        if (selection?.auto_scroll_next && frameScrollRef.current) {
          frameScrollRef.current.scrollBy({
            top: Math.round(frameScrollRef.current.clientHeight * 0.82),
            behavior: "smooth",
          });
        }
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Could not capture free-crop slice");
      } finally {
        setCapturing(false);
      }
      return;
    }

    if (pickerViewMode === "strip") {
      if (!stripManifest || stripManifest.total_height <= 0 || capturing) return;
      setCapturing(true);
      try {
        const res = await api.captureStudio3StripViewport(
          job.job_id,
          effStripRange.yStart,
          effStripRange.yEnd
        );
        setPanels((prev) => [...prev, res.captured_panel]);
        if (autoRandomizeFx && res.selection.items.length > 0) {
          const itemsNow = res.selection.items;
          const prevIt = itemsNow.length >= 2 ? itemsNow[itemsNow.length - 2] : null;
          const nextEff = pickNonRepeating(RANDOM_EFFECT_POOL, prevIt?.effect);
          const nextTx = pickNonRepeating(RANDOM_TRANSITION_POOL, prevIt?.transition_in);
          const patched = await api.patchStudio3PickerSelectionItem(job.job_id, res.captured_panel.id, {
            effect: nextEff,
            transition_in: nextTx,
          });
          setSelection(patched.selection);
          setSlots(patched.slots || []);
          setEstimatedDur(patched.estimated_duration_s || 0);
        } else {
          setSelection(res.selection);
          setSlots(res.slots || []);
          setEstimatedDur(res.estimated_duration_s || 0);
        }
        setActiveItemPanelId(res.captured_panel.id);
        toast.success(
          `Captured exact 9:16 slice (${effStripRange.yStart}–${effStripRange.yEnd}px)`
        );
        if (selection?.auto_scroll_next && frameScrollRef.current) {
          frameScrollRef.current.scrollBy({
            top: Math.round(frameScrollRef.current.clientHeight * 0.82),
            behavior: "smooth",
          });
        }
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Could not capture 9:16 strip frame");
      } finally {
        setCapturing(false);
      }
      return;
    }

    if (!currentPanel || !selection) return;
    const exists = selection.items.some((it) => it.panel_id === currentPanel.id);
    if (exists) {
      const next = selection.items.filter((it) => it.panel_id !== currentPanel.id);
      await persistSelection(next);
      if (activeItemPanelId === currentPanel.id) {
        setActiveItemPanelId(next[0]?.panel_id || null);
      }
      return;
    }

    // ALWAYS respect the simulated 9:16 screen bounds in Split Panels mode too:
    // if the panel extends above or below the frame, crop strictly to the visible viewport slice!
    const container = frameScrollRef.current;
    const panelEl = panelElRefs.current[currentPanel.id];
    if (container && panelEl && !capturing) {
      const cRect = container.getBoundingClientRect();
      const viewTop = cRect.top + cRect.height * (trimTopPct / 100);
      const viewBottom = cRect.bottom - cRect.height * (trimBottomPct / 100);
      const r = panelEl.getBoundingClientRect();
      if (r.height > 2 && viewBottom > viewTop + 4) {
        const y0_ratio = Math.max(0, Math.min(0.99, (viewTop - r.top) / r.height));
        const y1_ratio = Math.max(y0_ratio + 0.01, Math.min(1, (viewBottom - r.top) / r.height));
        const isClipped = y0_ratio > 0.02 || y1_ratio < 0.98;
        if (isClipped) {
          setCapturing(true);
          try {
            const res = await api.captureStudio3FreeSlices(job.job_id, [
              {
                panel_id: currentPanel.id,
                y0_ratio,
                y1_ratio,
              },
            ]);
            setPanels((prev) => [...prev, res.captured_panel]);
            if (autoRandomizeFx && res.selection.items.length > 0) {
              const itemsNow = res.selection.items;
              const prevIt = itemsNow.length >= 2 ? itemsNow[itemsNow.length - 2] : null;
              const nextEff = pickNonRepeating(RANDOM_EFFECT_POOL, prevIt?.effect);
              const nextTx = pickNonRepeating(RANDOM_TRANSITION_POOL, prevIt?.transition_in);
              const patched = await api.patchStudio3PickerSelectionItem(job.job_id, res.captured_panel.id, {
                effect: nextEff,
                transition_in: nextTx,
              });
              setSelection(patched.selection);
              setSlots(patched.slots || []);
              setEstimatedDur(patched.estimated_duration_s || 0);
            } else {
              setSelection(res.selection);
              setSlots(res.slots || []);
              setEstimatedDur(res.estimated_duration_s || 0);
            }
            setActiveItemPanelId(res.captured_panel.id);
            toast.success(
              `Cropped visible portion only (${res.captured_panel.width}×${res.captured_panel.height})`
            );
            if (selection.auto_scroll_next && frameScrollRef.current) {
              const step = Math.round(
                Math.min(frameScrollRef.current.clientHeight * 0.85, Math.max(120, r.bottom - viewBottom))
              );
              if (r.bottom - viewBottom > 40) {
                frameScrollRef.current.scrollBy({ top: step, behavior: "smooth" });
              } else if (currentIdx < visiblePanels.length - 1) {
                scrollToPanelIndex(currentIdx + 1);
              }
            }
          } catch (err) {
            toast.error(err instanceof Error ? err.message : "Could not crop visible panel slice");
          } finally {
            setCapturing(false);
          }
          return;
        }
      }
    }

    const lastIt = selection.items[selection.items.length - 1];
    const newItem: PickerSelectionItem = {
      panel_id: currentPanel.id,
      order: selection.items.length,
      fit_mode: "contain_blur",
      effect: autoRandomizeFx ? pickNonRepeating(RANDOM_EFFECT_POOL, lastIt?.effect) : "none",
      transition_in: autoRandomizeFx
        ? pickNonRepeating(RANDOM_TRANSITION_POOL, lastIt?.transition_in)
        : selection.items.length === 0
          ? "cut"
          : "fade",
      min_duration_s: 1.6,
      is_silent: false,
      narration_text: "",
      audio_path: null,
      audio_duration_s: 0,
      word_timings: [],
    };
    const next = [...selection.items, newItem];
    await persistSelection(next);
    setActiveItemPanelId(currentPanel.id);
    if (selection.auto_scroll_next && currentIdx < visiblePanels.length - 1) {
      scrollToPanelIndex(currentIdx + 1);
    }
  }, [
    pickerViewMode,
    computeFreeVisibleSlices,
    stripManifest,
    capturing,
    job.job_id,
    effStripRange,
    selection,
    autoRandomizeFx,
    toast,
    currentPanel,
    persistSelection,
    activeItemPanelId,
    currentIdx,
    visiblePanels.length,
    scrollToPanelIndex,
    trimTopPct,
    trimBottomPct,
  ]);

  const handleUndoPick = useCallback(async () => {
    if (undoHistory.length === 0 || !selection) return;
    const prev = undoHistory[undoHistory.length - 1];
    setUndoHistory((h) => h.slice(0, -1));
    setSelection({ ...selection, items: prev });
    try {
      const res = await api.saveStudio3PickerSelection(job.job_id, { items: prev });
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
    } catch {
      // keep optimistic
    }
  }, [undoHistory, selection, job.job_id]);

  // Keyboard shortcuts: Enter/Space select, ArrowUp/ArrowDown snap, Esc undo (and modal prev/next/close)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (selectedModalIdx !== null) {
        if (e.key === "Escape") {
          e.preventDefault();
          setSelectedModalIdx(null);
        } else if (e.key === "ArrowLeft" && selectedModalIdx > 0) {
          e.preventDefault();
          setSelectedModalIdx((i) => (i !== null && i > 0 ? i - 1 : i));
        } else if (
          e.key === "ArrowRight" &&
          selection &&
          selectedModalIdx < selection.items.length - 1
        ) {
          e.preventDefault();
          setSelectedModalIdx((i) =>
            i !== null && selection && i < selection.items.length - 1 ? i + 1 : i
          );
        }
        return;
      }
      const tag = (document.activeElement?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (browserPlaying || pickerViewMode === "selected") return;
      if (e.key === "Enter" || e.key === " " || e.code === "Space") {
        e.preventDefault();
        handleToggleSelectCurrent();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        if ((pickerViewMode === "strip" || pickerViewMode === "free") && frameScrollRef.current) {
          frameScrollRef.current.scrollBy({ top: 140, behavior: "smooth" });
        } else {
          scrollToPanelIndex(currentIdx + 1);
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if ((pickerViewMode === "strip" || pickerViewMode === "free") && frameScrollRef.current) {
          frameScrollRef.current.scrollBy({ top: -140, behavior: "smooth" });
        } else {
          scrollToPanelIndex(currentIdx - 1);
        }
      } else if (e.key === "Escape") {
        e.preventDefault();
        handleUndoPick();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    browserPlaying,
    handleToggleSelectCurrent,
    scrollToPanelIndex,
    currentIdx,
    handleUndoPick,
    pickerViewMode,
    selectedModalIdx,
    selection,
  ]);

  // In-browser synced reel preview player
  const stopBrowserPreview = useCallback(() => {
    if (browserTimerRef.current) {
      window.clearTimeout(browserTimerRef.current);
      browserTimerRef.current = null;
    }
    if (browserAudioRef.current) {
      browserAudioRef.current.pause();
      browserAudioRef.current = null;
    }
    setBrowserPlaying(false);
    setPlayIndex(0);
  }, []);

  useEffect(() => {
    if (!browserPlaying || !selection || selection.items.length === 0) return;
    if (playIndex >= selection.items.length) {
      stopBrowserPreview();
      return;
    }
    const item = selection.items[playIndex];
    const durMs = Math.max(800, Math.round((slots[playIndex]?.duration_s || item.min_duration_s || 1.8) * 1000));
    if (item.audio_path && !item.is_silent) {
      const a = new Audio(api.getStudio3AudioUrl(job.job_id, item.audio_path));
      browserAudioRef.current = a;
      a.play().catch(() => {});
    }
    browserTimerRef.current = window.setTimeout(() => {
      if (browserAudioRef.current) {
        browserAudioRef.current.pause();
      }
      setPlayIndex((p) => p + 1);
    }, durMs);
    return () => {
      if (browserTimerRef.current) window.clearTimeout(browserTimerRef.current);
      if (browserAudioRef.current) browserAudioRef.current.pause();
    };
  }, [browserPlaying, playIndex, selection, slots, job.job_id, stopBrowserPreview]);

  const handleRandomizeFx = async () => {
    if (!selection || selection.items.length === 0) return;
    let prevEff: PickerEffectMode | null = null;
    let prevTx: Studio3TransitionEffect | null = null;
    const randomized = selection.items.map((it) => {
      const eff = pickNonRepeating(RANDOM_EFFECT_POOL, prevEff);
      const tx = pickNonRepeating(RANDOM_TRANSITION_POOL, prevTx);
      prevEff = eff;
      prevTx = tx;
      return {
        ...it,
        effect: eff,
        transition_in: tx,
      };
    });
    await persistSelection(randomized);
    toast.success(`Randomized unique effects & transitions across ${randomized.length} selected panels!`);
  };

  const handleRunAutoPick = async () => {
    if (autoPicking) return;
    setAutoPicking(true);
    try {
      const res = await api.autoPickStudio3StripPanels(job.job_id, {
        target_count: autoPickCount,
        replace_existing: autoPickReplace,
        avoid_repeats: autoPickNoRepeat,
        use_vision_rerank: autoPickVision,
        auto_randomize_fx: autoPickRandFx,
        auto_generate_cover: autoPickCover,
        custom_prompt: autoPickPrompt.trim(),
        focus: autoPickFocus,
      });
      setPanels((prev) => {
        const seen = new Set(prev.map((p) => p.id));
        const added = res.captured_panels.filter((p) => !seen.has(p.id));
        return [...prev, ...added];
      });
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      const reasonMap: Record<
        string,
        {
          score: number;
          reason: string;
          runner_ups?: { y_start: number; y_end: number; score: number; reason: string }[];
        }
      > = {};
      for (const pk of res.summary.picks || []) {
        reasonMap[pk.panel_id] = {
          score: pk.score,
          reason: pk.reason,
          runner_ups: pk.runner_ups || [],
        };
      }
      setAutoPickReasons((prev) => (autoPickReplace ? reasonMap : { ...prev, ...reasonMap }));
      if (res.summary.cover_path) {
        onJobUpdate({
          ...job,
          render_outputs: {
            ...(job.render_outputs || {
              preview_mp4: null,
              final_mp4: null,
              hook_variants: [],
              cover_path: null,
              post_txt_path: null,
              ass_path: null,
              srt_path: null,
              post_pack: null,
              retention_warnings: [],
              duration: 0,
              width: 1080,
              height: 1920,
              fps: 30,
              encoder: "libx264",
              audio_lufs_target: -14,
              rendered_at: "",
            }),
            cover_path: res.summary.cover_path,
          },
        });
      }
      if (res.selection.items.length > 0) {
        setActiveItemPanelId(res.selection.items[0].panel_id);
      }
      setPickerViewMode("selected");
      setShowAutoPick(false);
      toast.success(
        `AI picked ${res.summary.picked_count} unique best panels (scanned ${res.summary.scanned_windows} views${
          res.summary.vision_rerank_used ? " · Vision AI boosted" : ""
        }${res.summary.cover_path ? " · Cover set!" : ""})!`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "AI Auto-Pick failed");
    } finally {
      setAutoPicking(false);
    }
  };

  const handleOpenSwapPicker = async (panelId: string) => {
    if (swapPickerPid === panelId) {
      setSwapPickerPid(null);
      return;
    }
    const info = autoPickReasons[panelId];
    const rus = info?.runner_ups || [];
    if (rus.length === 0) return;
    setSwapPickerPid(panelId);
    setLoadingSwapPreviews(true);
    try {
      const entries = await Promise.all(
        rus.map(async (ru) => {
          const key = `${ru.y_start}_${ru.y_end}`;
          if (swapPreviewUrls[key]) return [key, swapPreviewUrls[key]] as const;
          try {
            const url = await api.fetchStudio3StripCropPreviewBlob(job.job_id, ru.y_start, ru.y_end, 220);
            return [key, url] as const;
          } catch {
            return [key, ""] as const;
          }
        })
      );
      setSwapPreviewUrls((prev) => {
        const next = { ...prev };
        for (const [k, u] of entries) {
          if (u) next[k] = u;
        }
        return next;
      });
    } finally {
      setLoadingSwapPreviews(false);
    }
  };

  const handleSwapRunnerUp = async (panelId: string, runnerIdx = 0) => {
    const info = autoPickReasons[panelId];
    const ru = info?.runner_ups?.[runnerIdx];
    if (!ru || swappingPid) return;
    setSwappingPid(panelId);
    setSwapPickerPid(null);
    try {
      const res = await api.swapStudio3StripPanel(job.job_id, panelId, ru.y_start, ru.y_end);
      setPanels((prev) => [...prev, res.captured_panel]);
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      setAutoPickReasons((prev) => {
        const next = { ...prev };
        delete next[panelId];
        next[res.captured_panel.id] = {
          score: ru.score,
          reason: `Swapped · ${ru.reason}`,
          runner_ups: (info.runner_ups || []).filter((_, i) => i !== runnerIdx),
        };
        return next;
      });
      if (activeItemPanelId === panelId) {
        setActiveItemPanelId(res.captured_panel.id);
      }
      toast.success(`Swapped panel with runner-up (${ru.reason})!`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not swap runner-up panel");
    } finally {
      setSwappingPid(null);
    }
  };

  const handleAutoCastVoices = async () => {
    if (!selection || selection.items.length === 0 || autoCasting) return;
    setAutoCasting(true);
    try {
      const res = await api.autoCastStudio3Voices(job.job_id);
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      const uniqueVoices = new Set(Object.values(res.assignments || {})).size;
      toast.success(`Auto-cast ${uniqueVoices} distinct character voice(s) across ${selection.items.length} panels!`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Auto-cast failed");
    } finally {
      setAutoCasting(false);
    }
  };

  const handleApplyBulkPatch = async (
    targetIds: string[],
    patch: {
      fit_mode?: PickerFitMode;
      effect?: PickerEffectMode;
      transition_in?: Studio3TransitionEffect;
      min_duration_s?: number;
      emotion?: string;
    }
  ) => {
    if (!selection || targetIds.length === 0) {
      toast.error("Select at least one target panel first.");
      return;
    }
    if (
      patch.fit_mode === undefined &&
      patch.effect === undefined &&
      patch.transition_in === undefined &&
      patch.min_duration_s === undefined &&
      patch.emotion === undefined
    ) {
      toast.error("Choose at least one setting (Fit, Effect, Transition, Duration, or Emotion) to apply.");
      return;
    }
    setBulkApplying(true);
    try {
      setUndoHistory((h) => [...h.slice(-14), selection.items]);
      const res = await api.bulkPatchStudio3SelectionItems(job.job_id, {
        panel_ids: targetIds,
        ...patch,
      });
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      toast.success(`Applied settings to ${res.updated_count} selected panel(s)!`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Bulk update failed");
    } finally {
      setBulkApplying(false);
    }
  };

  const handlePatchItem = async (
    panelId: string,
    patch: Partial<{
      fit_mode: PickerFitMode;
      effect: PickerEffectMode;
      transition_in: Studio3TransitionEffect;
      min_duration_s: number;
      is_silent: boolean;
      narration_text: string;
      caption_text: string;
      voice_override: string;
      emotion: string;
      speaker_name: string;
      speaker_role: string;
      voice_direction: string;
    }>
  ) => {
    if (!selection) return;
    setSelection({
      ...selection,
      items: selection.items.map((it) => (it.panel_id === panelId ? { ...it, ...patch } : it)),
    });
    try {
      const res = await api.patchStudio3PickerSelectionItem(job.job_id, panelId, patch);
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Update failed");
    }
  };

  const handleGenerateNarration = async (
    targetPanelId: string | null = null,
    lineInstruction?: string
  ) => {
    if (!selection || selection.items.length === 0) {
      toast.error("Select one or more panels inside the 9:16 frame first.");
      return;
    }
    if (targetPanelId) setRegenPid(targetPanelId);
    else setNarrating(true);
    try {
      const res = await api.generateStudio3PickerNarration(job.job_id, {
        tone: selection.tone,
        language: selection.language,
        words_per_panel: selection.words_per_panel,
        allow_spoilers: selection.allow_spoilers,
        include_sfx_ocr: selection.include_sfx_ocr,
        character_names: selection.character_names || "",
        custom_instruction: selection.custom_instruction || "",
        target_panel_id: targetPanelId,
        line_instruction: lineInstruction?.trim() || null,
      });
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      toast.success(
        targetPanelId
          ? "Regenerated panel narration — review text before generating voice!"
          : `Generated narration for ${res.selection.items.length} panels — review & edit below before generating voice!`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Narration generation failed");
    } finally {
      setNarrating(false);
      setRegenPid(null);
    }
  };

  // Keyboard arrow navigation (← / →) to step through Step 2 Script Review cards smoothly
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if ((e.target as HTMLElement | null)?.isContentEditable) return;
      if (!selection || selection.items.length < 2) return;
      const curIdx = Math.max(
        0,
        selection.items.findIndex((it) => it.panel_id === activeItemPanelId)
      );
      const nextIdx =
        e.key === "ArrowRight"
          ? Math.min(selection.items.length - 1, curIdx + 1)
          : Math.max(0, curIdx - 1);
      if (nextIdx !== curIdx) {
        e.preventDefault();
        setActiveItemPanelId(selection.items[nextIdx].panel_id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selection, activeItemPanelId]);

  const handleSynthesizeTts = async () => {
    if (!selection || selection.items.length === 0) {
      toast.error("Select panels and generate/write narration first.");
      return;
    }
    if (selection.enable_voice === false || selection.voice_id === "none") {
      toast.success("Voice is OFF — skip straight to Render (no TTS needed)!");
      return;
    }
    setVoicing(true);
    const skipAlign = selection.caption_style === "none" || selection.burn_captions === false;
    try {
      const res = await api.synthesizeStudio3PickerTts(job.job_id, {
        voice_id: selection.voice_id,
        voice_engine: selection.voice_engine,
        voice_speed: selection.voice_speed,
        voice_pitch_semitones: selection.voice_pitch_semitones,
        skip_word_align: skipAlign,
      });
      setSelection(res.selection);
      setSlots(res.slots || []);
      setEstimatedDur(res.estimated_duration_s || 0);
      toast.success(
        skipAlign
          ? `TTS audio ready (${res.estimated_duration_s.toFixed(1)}s · Whisper alignment skipped!)`
          : `Synced TTS ready (${res.estimated_duration_s.toFixed(1)}s total)`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Voice synthesis failed");
    } finally {
      setVoicing(false);
    }
  };

  const handleRenderPicker = async (previewMode: boolean) => {
    if (!selection || selection.items.length === 0) {
      toast.error("Select at least one panel first.");
      return;
    }
    const burnCaps = selection.caption_style !== "none" && selection.burn_captions !== false;
    const voiceOn = selection.enable_voice !== false && selection.voice_id !== "none";
    setRenderingMode(previewMode ? "preview" : "final");
    try {
      const updated = previewMode
        ? await api.previewStudio3PickerReel(job.job_id, {
            enable_voice: voiceOn,
            burn_captions: burnCaps,
            caption_style: selection.caption_style,
            caption_font_name: selection.caption_font_name,
            caption_font_size: selection.caption_font_size,
            caption_position: selection.caption_position,
            music_track: selection.music_track,
            color_look: selection.color_look,
            enable_sfx: selection.enable_sfx,
            speed_lines: selection.speed_lines,
            hook_text: selection.hook_text,
            watermark_text: selection.watermark_text ?? getBrandKit().watermarkHandle ?? "",
            progress_bar: selection.progress_bar ?? true,
          })
        : await api.renderStudio3PickerReel(job.job_id, {
            enable_voice: voiceOn,
            burn_captions: burnCaps,
            caption_style: selection.caption_style,
            caption_font_name: selection.caption_font_name,
            caption_font_size: selection.caption_font_size,
            caption_position: selection.caption_position,
            music_track: selection.music_track,
            color_look: selection.color_look,
            enable_sfx: selection.enable_sfx,
            speed_lines: selection.speed_lines,
            hook_text: selection.hook_text,
            watermark_text: selection.watermark_text ?? getBrandKit().watermarkHandle ?? "",
            progress_bar: selection.progress_bar ?? true,
          });
      onJobUpdate(updated);
      toast.success(previewMode ? "Started 540×960 fast preview" : "Started 1080×1920 synced reel export");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start render");
    } finally {
      setRenderingMode(null);
    }
  };

  const handleTestVoice = async () => {
    if (!selection || previewingVoice) return;
    setPreviewingVoice(true);
    try {
      const sample =
        selection.language === "hi"
          ? "एक पल में सब कुछ बदलने वाला है, ध्यान से देखिए!"
          : "This is the exact moment nobody saw coming.";
      const blob = await api.previewStudio3Voice(selection.voice_id, {
        text: sample,
        language: selection.language,
        speed: selection.voice_speed,
        pitch_semitones: selection.voice_pitch_semitones,
        tts_provider: selection.voice_engine,
      });
      const url = URL.createObjectURL(blob);
      if (voicePreviewAudioRef.current) voicePreviewAudioRef.current.pause();
      const a = new Audio(url);
      voicePreviewAudioRef.current = a;
      a.onended = () => URL.revokeObjectURL(url);
      await a.play();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Voice sample failed");
    } finally {
      setPreviewingVoice(false);
    }
  };

  const handleSavePanelOcr = async (panelId: string, ocrText: string, ignored?: boolean) => {
    setSavingOcr(true);
    try {
      const res = await api.patchStudio3PickerPanel(job.job_id, panelId, { ocr_text: ocrText, ignored });
      setPanels((prev) => prev.map((p) => (p.id === panelId ? res.panel : p)));
      if (ignored !== undefined) {
        loadStrip(true);
      }
      toast.success(ignored !== undefined ? (ignored ? "Panel ignored from context" : "Panel restored") : "OCR text saved");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not save panel edit");
    } finally {
      setSavingOcr(false);
    }
  };

  const selectedCount = selection?.items.length || 0;
  const activeItem =
    selection?.items.find((it) => it.panel_id === activeItemPanelId) ||
    selection?.items[0] ||
    null;
  const activePanelObj = activeItem ? panels.find((p) => p.id === activeItem.panel_id) || null : null;
  const playingItem = browserPlaying && selection?.items[playIndex] ? selection.items[playIndex] : null;
  const playingPanel = playingItem ? panels.find((p) => p.id === playingItem.panel_id) : null;

  const out = job.render_outputs;
  const outMp4 = out?.final_mp4 || out?.preview_mp4 || null;
  const outUrl = outMp4 ? api.getStudio3OutputUrl(job.job_id, outMp4, out?.rendered_at || "") : null;

  return (
    <div className="space-y-4">
      {/* Top OCR Status & Quick Picker Toolbar */}
      <Card className="p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 text-xs font-medium text-cf-text">
            <ScanText className="w-4 h-4 text-cf-accent" />
            <span>
              Background OCR: <strong className="text-cf-accent">{ocrDone}/{ocrTotal}</strong> panels indexed
            </span>
            {ocrRunning && <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />}
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setOcrRunning(true);
              api
                .triggerStudio3BackgroundOcr(job.job_id, true, Boolean(selection?.include_sfx_ocr))
                .then(() => toast.success("Refreshing cached OCR across all panels"))
                .catch((e) => toast.error(e instanceof Error ? e.message : "OCR failed"));
            }}
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Re-run OCR
          </Button>
          <label className="flex items-center gap-1.5 text-xs text-cf-muted cursor-pointer">
            <input
              type="checkbox"
              checked={hideIgnored}
              onChange={(e) => setHideIgnored(e.target.checked)}
              className="accent-[#c1fb79]"
            />
            Hide Ignored / Ads
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <button
            type="button"
            disabled={visiblePanels.length === 0 || autoPicking}
            onClick={() => setShowAutoPick((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-gradient-to-r from-[#c1fb79] to-[#72f5a8] text-[#08130c] font-bold text-xs shadow-[0_0_20px_-6px_rgba(193,251,121,0.75)] hover:brightness-105 disabled:opacity-45 cursor-pointer transition"
          >
            {autoPicking ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Sparkles className="w-3.5 h-3.5" />
            )}
            {autoPicking ? "AI Scanning Strip..." : "AI Auto-Pick Best Panels"}
          </button>
          <span
            className={`px-3 py-1 rounded-full border font-medium tabular-nums ${
              estimatedDur > 90
                ? "border-cf-error/60 bg-cf-error/15 text-cf-error"
                : estimatedDur > 60
                  ? "border-amber-400/60 bg-amber-500/15 text-amber-200"
                  : "border-cf-accent/45 bg-cf-moss/35 text-cf-accent"
            }`}
          >
            Selected: {selectedCount} (≈ {estimatedDur.toFixed(1)}s)
          </span>
          {estimatedDur > 60 && (
            <span className="text-[11px] text-amber-300 flex items-center gap-1">
              <AlertTriangle className="w-3.5 h-3.5" />
              {estimatedDur > 90 ? ">90s Reels limit" : ">60s Shorts limit"}
            </span>
          )}
        </div>
      </Card>

      {/* AI Auto-Pick Best Panels Control Drawer (Continuous Strip Intelligence) */}
      {showAutoPick && (
        <Card className="p-4 border-cf-accent/55 bg-gradient-to-br from-cf-moss/25 via-cf-panel to-cf-deep space-y-3 text-xs cf-animate-enter">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold text-cf-text flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-cf-accent" />
                AI Auto-Pick Best 9:16 Panels (From Continuous Strip)
              </h3>
              <p className="text-[11px] text-cf-muted mt-0.5">
                Automatically scans the stitched chapter strip, snaps cleanly to gutters, picks the sharpest artwork, character portraits &amp; action spreads across the whole story with <strong>zero repeats</strong> (spatial + dHash deduplication). Then you customize voice, captions &amp; FX manually!
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowAutoPick(false)}
              className="p-1 rounded-lg text-cf-muted hover:text-cf-text cursor-pointer"
              aria-label="Close AI Auto-Pick"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            <label className="space-y-1">
              <span className="text-[11px] font-medium text-cf-text">
                Panels to Pick: <strong className="text-cf-accent">{autoPickCount}</strong>
              </span>
              <input
                type="range"
                min={3}
                max={20}
                value={autoPickCount}
                onChange={(e) => setAutoPickCount(Number(e.target.value))}
                className="w-full accent-[#c1fb79]"
              />
            </label>

            <label className="space-y-1">
              <span className="text-[11px] font-medium text-cf-text">AI Focus Priority</span>
              <select
                value={autoPickFocus}
                onChange={(e) =>
                  setAutoPickFocus(e.target.value as "balanced" | "characters" | "action" | "artwork")
                }
                className="cf-input py-1.5 text-xs"
              >
                <option value="balanced">Balanced (Characters + Art + Action)</option>
                <option value="characters">Characters &amp; Faces First</option>
                <option value="artwork">Vibrant Artwork &amp; Scenery</option>
                <option value="action">Action, VFX &amp; High Detail</option>
              </select>
            </label>

            <div className="space-y-1.5 pt-0.5">
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-cf-text">
                <input
                  type="checkbox"
                  checked={autoPickNoRepeat}
                  onChange={(e) => setAutoPickNoRepeat(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                <span>Strict No-Repeat Panels (dHash)</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-cf-text">
                <input
                  type="checkbox"
                  checked={autoPickReplace}
                  onChange={(e) => setAutoPickReplace(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                <span>Replace Existing Selection</span>
              </label>
            </div>

            <div className="space-y-1.5 pt-0.5">
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-cf-text">
                <input
                  type="checkbox"
                  checked={autoPickVision}
                  onChange={(e) => setAutoPickVision(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                <span>Vision AI Re-Rank (Free OpenRouter VL)</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-cf-text">
                <input
                  type="checkbox"
                  checked={autoPickRandFx}
                  onChange={(e) => setAutoPickRandFx(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                <span>Auto Random FX &amp; Transitions</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer text-[11px] text-cf-text">
                <input
                  type="checkbox"
                  checked={autoPickCover}
                  onChange={(e) => setAutoPickCover(e.target.checked)}
                  className="accent-[#c1fb79]"
                />
                <span>Auto-Set Best Cover Thumbnail</span>
              </label>
            </div>
          </div>

          <div>
            <input
              type="text"
              value={autoPickPrompt}
              onChange={(e) => setAutoPickPrompt(e.target.value)}
              placeholder='Optional AI focus prompt (e.g. "fight scenes only, skip flashbacks")'
              className="cf-input py-1.5 text-xs"
            />
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
            <Button size="sm" variant="secondary" onClick={() => setShowAutoPick(false)}>
              Cancel
            </Button>
            <Button size="sm" disabled={autoPicking} onClick={handleRunAutoPick}>
              {autoPicking ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              {autoPicking
                ? "Scanning Strip & Picking Best Panels..."
                : `Run AI Auto-Pick (${autoPickCount} Panels)`}
            </Button>
          </div>
        </Card>
      )}

      {/* Main Picker Grid: Fixed 9:16 Picker Frame (Left/Center) + Narration/Inspector (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* LEFT: Fixed 9:16 Scrollable Panel Picker */}
        <Card className="lg:col-span-5 p-3 sm:p-4 flex flex-col items-center space-y-2.5 sm:space-y-3 min-w-0">
          <div className="w-full flex flex-wrap items-center justify-between gap-2 text-xs min-w-0">
            <div className="flex items-center gap-1.5 min-w-0 w-full sm:w-auto">
              <div className="inline-flex flex-nowrap sm:flex-wrap overflow-x-auto cf-no-scrollbar max-w-full p-0.5 rounded-lg bg-cf-deep border border-cf-border">
                <button
                  type="button"
                  onClick={(e) => {
                    e.currentTarget.blur();
                    setPickerViewMode("free");
                  }}
                  className={`shrink-0 whitespace-nowrap px-2.5 sm:px-2 py-1.5 sm:py-1 rounded-md text-[11px] font-medium transition ${
                    pickerViewMode === "free" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
                  }`}
                  title="Fastest mode: scroll individual panels flush and stitch ONLY what you capture"
                >
                  Free Crop
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.currentTarget.blur();
                    setPickerViewMode("strip");
                  }}
                  className={`shrink-0 whitespace-nowrap px-2.5 sm:px-2 py-1.5 sm:py-1 rounded-md text-[11px] font-medium transition ${
                    pickerViewMode === "strip" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  Continuous Strip
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.currentTarget.blur();
                    setPickerViewMode("panels");
                  }}
                  className={`shrink-0 whitespace-nowrap px-2.5 sm:px-2 py-1.5 sm:py-1 rounded-md text-[11px] font-medium transition ${
                    pickerViewMode === "panels" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  Split Panels
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.currentTarget.blur();
                    setPickerViewMode("selected");
                  }}
                  className={`shrink-0 whitespace-nowrap px-2.5 sm:px-2 py-1.5 sm:py-1 rounded-md text-[11px] font-medium transition ${
                    pickerViewMode === "selected" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  Selected ({selectedCount})
                </button>
              </div>
              {pickerViewMode === "panels" && (
                <div className="flex items-center gap-1.5 shrink-0">
                  <span className="text-cf-dim">
                    {visiblePanels.length > 0 ? `${currentIdx + 1}/${visiblePanels.length}` : "0"}
                  </span>
                  <button
                    type="button"
                    onClick={() => setShowOcrOrder((v) => !v)}
                    title="Show numbered OCR speech-bubble reading order (1 → 2 → 3)"
                    className={`px-1.5 py-0.5 rounded border text-[10px] font-mono cursor-pointer ${
                      showOcrOrder
                        ? "bg-cf-moss border-cf-accent/50 text-cf-accent"
                        : "bg-cf-deep border-cf-border text-cf-dim hover:text-cf-text"
                    }`}
                  >
                    #OCR
                  </button>
                </div>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setShowSafeZone((v) => !v)}
                title="Toggle YouTube Shorts / Reels UI safe-zone mask"
                className={`px-2 py-1 rounded-md border text-[10px] font-mono cursor-pointer shrink-0 ${
                  showSafeZone
                    ? "bg-red-500/20 border-red-400/60 text-red-300"
                    : "bg-cf-deep border-cf-border text-cf-dim hover:text-cf-text"
                }`}
              >
                Safe Zone
              </button>
              <input
                type="number"
                min={1}
                max={Math.max(1, visiblePanels.length)}
                value={jumpInput}
                onChange={(e) => setJumpInput(e.target.value)}
                placeholder="#"
                className="cf-input py-1 px-2 text-xs w-14"
              />
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  const n = Number(jumpInput);
                  if (n >= 1 && n <= visiblePanels.length) scrollToPanelIndex(n - 1);
                }}
              >
                Go
              </Button>
              {selectedCount > 0 && (
                <Button
                  size="sm"
                  variant={browserPlaying ? "secondary" : "primary"}
                  onClick={() => (browserPlaying ? stopBrowserPreview() : (setPlayIndex(0), setBrowserPlaying(true)))}
                >
                  {browserPlaying ? <Square className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                  {browserPlaying ? "Stop" : "Play Sync"}
                </Button>
              )}
            </div>
          </div>

          {/* Live Free Crop readout + Trim Handles (NO full-chapter stitching required) */}
          {pickerViewMode === "free" && (
            <div className="w-full space-y-1.5">
              <div className="w-full px-2.5 py-1.5 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between gap-2 text-[11px]">
                <span className="text-cf-accent font-medium truncate">
                  ⚡ Fast Free Crop · {freeSpanText}
                </span>
                <span className="text-[10px] text-cf-dim shrink-0">
                  Only captured slice gets stitched
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2 px-1 text-[10px] text-cf-dim">
                <label className="flex items-center gap-1.5">
                  <span className="shrink-0">Top Cut {trimTopPct}%</span>
                  <input
                    type="range"
                    min={0}
                    max={35}
                    value={trimTopPct}
                    onChange={(e) => setTrimTopPct(Number(e.target.value))}
                    className="w-full accent-[#c1fb79]"
                  />
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="shrink-0">Bottom Cut {trimBottomPct}%</span>
                  <input
                    type="range"
                    min={0}
                    max={35}
                    value={trimBottomPct}
                    onChange={(e) => setTrimBottomPct(Number(e.target.value))}
                    className="w-full accent-[#c1fb79]"
                  />
                </label>
              </div>
            </div>
          )}

          {/* Live continuous viewport readout + Snap to Gutter + Trim Handles */}
          {pickerViewMode === "strip" && stripManifest && (
            <div className="w-full space-y-1.5">
              <div className="w-full px-2.5 py-1.5 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between gap-2 text-[11px]">
                <span className="text-cf-accent font-medium tabular-nums">
                  Crop: Y {effStripRange.yStart}–{effStripRange.yEnd}px
                </span>
                <span className="text-cf-muted truncate flex-1">
                  {overlappingSlices.length > 0
                    ? `Spans #${overlappingSlices[0].order + 1}${
                        overlappingSlices.length > 1
                          ? `–#${overlappingSlices[overlappingSlices.length - 1].order + 1}`
                          : ""
                      }${overlappingSlices.some((s) => s.ocr_text) ? ` · "${overlappingSlices.find((s) => s.ocr_text)?.ocr_text.slice(0, 28)}..."` : ""}`
                    : "Scroll across any seam"}
                </span>
                <button
                  type="button"
                  disabled={snappingStrip}
                  onClick={handleSnapStripToGutter}
                  title="Snap crop edges cleanly to white/black horizontal gutters"
                  className="px-2 py-0.5 rounded-md bg-cf-moss/50 border border-cf-accent/40 text-cf-accent hover:bg-cf-accent/20 text-[10px] font-medium inline-flex items-center gap-1 shrink-0 disabled:opacity-45"
                >
                  <Scissors className="w-2.5 h-2.5" />
                  {snappingStrip ? "Snapping..." : "Snap Gutter"}
                </button>
              </div>
              <div className="grid grid-cols-2 gap-2 px-1 text-[10px] text-cf-dim">
                <label className="flex items-center gap-1.5">
                  <span className="shrink-0">Top Cut {trimTopPct}%</span>
                  <input
                    type="range"
                    min={0}
                    max={35}
                    value={trimTopPct}
                    onChange={(e) => setTrimTopPct(Number(e.target.value))}
                    className="w-full accent-[#c1fb79]"
                  />
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="shrink-0">Bottom Cut {trimBottomPct}%</span>
                  <input
                    type="range"
                    min={0}
                    max={35}
                    value={trimBottomPct}
                    onChange={(e) => setTrimBottomPct(Number(e.target.value))}
                    className="w-full accent-[#c1fb79]"
                  />
                </label>
              </div>
            </div>
          )}

          {/* FIXED 9:16 CONTAINER — compact Android phone simulator on mobile, exact 72vh/580px on PC */}
          <div
            onTouchStart={(e) => {
              const t = e.touches[0];
              if (!t) return;
              touchStartRef.current = { x: t.clientX, y: t.clientY, time: Date.now() };
            }}
            onTouchEnd={(e) => {
              const start = touchStartRef.current;
              touchStartRef.current = null;
              const t = e.changedTouches[0];
              if (!start || !t) return;
              const dx = t.clientX - start.x;
              const dy = t.clientY - start.y;
              const elapsed = Date.now() - start.time;

              // Horizontal swipe moves between panels in Split Panels / Selected view
              if (
                (pickerViewMode === "panels" || pickerViewMode === "selected") &&
                Math.abs(dx) > 55 &&
                Math.abs(dx) > Math.abs(dy) * 1.4
              ) {
                if (typeof navigator !== "undefined" && navigator.vibrate) navigator.vibrate(12);
                if (dx < 0) {
                  scrollToPanelIndex(Math.min(visiblePanels.length - 1, currentIdx + 1));
                } else {
                  scrollToPanelIndex(Math.max(0, currentIdx - 1));
                }
                return;
              }

              // Double-tap captures the current view quickly on mobile
              if (Math.abs(dx) < 18 && Math.abs(dy) < 18 && elapsed < 260) {
                const now = Date.now();
                if (now - lastTapRef.current < 320) {
                  lastTapRef.current = 0;
                  if (typeof navigator !== "undefined" && navigator.vibrate) navigator.vibrate(18);
                  if (pickerViewMode !== "selected") {
                    handleToggleSelectCurrent();
                  }
                } else {
                  lastTapRef.current = now;
                }
              }
            }}
            className="relative bg-[#07090b] border-[3px] md:border-2 border-cf-border/95 md:border-cf-border rounded-[28px] md:rounded-2xl overflow-hidden shadow-[0_14px_38px_-12px_rgba(0,0,0,0.88)] md:shadow-[0_12px_36px_-12px_rgba(0,0,0,0.85)] h-[50dvh] max-h-[430px] md:max-h-none md:h-[min(72vh,580px)] w-auto aspect-[9/16] mx-auto"
          >
            {/* Subtle Android punch-hole camera bar (mobile only, PC untouched) */}
            <div
              aria-hidden="true"
              className="md:hidden pointer-events-none absolute top-1.5 inset-x-0 z-20 flex justify-center"
            >
              <div className="w-12 h-2.5 rounded-full bg-black/75 border border-white/10 flex items-center justify-center">
                <span className="w-1.5 h-1.5 rounded-full bg-neutral-700" />
              </div>
            </div>

            {/* Optional YouTube Shorts / Reels Safe-Zone UI Overlay */}
            {showSafeZone && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 z-20 flex flex-col justify-between"
              >
                <div className="h-[11%] bg-red-500/12 border-b border-dashed border-red-400/60 flex items-end justify-center pb-0.5">
                  <span className="text-[9px] font-mono text-red-200/90 bg-black/50 px-1 rounded">
                    Top UI Safe Margin
                  </span>
                </div>
                <div className="flex-1 flex justify-end items-end pb-4 pr-1.5">
                  <div className="flex flex-col gap-2.5 items-center text-[9px] text-white/80 bg-black/40 border border-dashed border-white/35 rounded-lg px-1.5 py-2">
                    <span>♥</span>
                    <span>💬</span>
                    <span>↗</span>
                    <span>⋮</span>
                  </div>
                </div>
                <div className="h-[22%] bg-red-500/14 border-t border-dashed border-red-400/65 flex items-start justify-start p-2">
                  <span className="text-[9px] font-mono text-red-200/90 bg-black/55 px-1.5 py-0.5 rounded">
                    Shorts Title / Caption Danger Zone
                  </span>
                </div>
              </div>
            )}
            {browserPlaying && playingPanel ? (
              <div className="w-full h-full relative flex items-center justify-center bg-black overflow-hidden">
                <style>{`@keyframes cfPanDown { 0% { object-position: 50% 0%; } 100% { object-position: 50% 100%; } }`}</style>
                <TunnelImage
                  key={`${playingPanel.id}_${playIndex}`}
                  src={api.getStudio3PanelImageUrl(job.job_id, playingPanel.id, "original", 900)}
                  alt={playingPanel.id}
                  eager
                  style={
                    playingItem?.fit_mode === "pan_down"
                      ? {
                          animation: `cfPanDown ${Math.max(1.0, slots[playIndex]?.duration_s || playingItem.min_duration_s || 2.0).toFixed(2)}s linear forwards`,
                        }
                      : undefined
                  }
                  className={
                    playingItem?.fit_mode === "cover"
                      ? "w-full h-full object-cover"
                      : playingItem?.fit_mode === "pan_down"
                        ? "w-full h-full object-cover object-top"
                        : "w-full h-auto max-h-full object-contain"
                  }
                />
                {playingItem?.narration_text && (
                  <div className="absolute inset-x-4 bottom-12 p-2.5 rounded-xl bg-black/75 border border-white/15 text-center text-xs font-bold text-white shadow-lg">
                    {playingItem.narration_text}
                  </div>
                )}
                <div className="absolute top-2.5 left-2.5 px-2.5 py-1 rounded-full bg-black/70 text-[11px] font-medium text-cf-accent">
                  Playing {playIndex + 1}/{selection?.items.length || 0} ({(slots[playIndex]?.duration_s || 1.6).toFixed(1)}s)
                </div>
              </div>
            ) : pickerViewMode === "free" ? (
              <div className="relative w-full h-full">
                <div
                  ref={frameScrollRef}
                  onScroll={syncFreeScrollSpan}
                  className="w-full h-full overflow-y-auto [&::-webkit-scrollbar]:hidden p-0 m-0 leading-none"
                  style={{ scrollbarWidth: "none" }}
                >
                  {visiblePanels.length === 0 ? (
                    <div className="h-full flex items-center justify-center text-xs text-cf-dim text-center px-6">
                      Fetch or upload a chapter first to scroll panels instantly without stitching.
                    </div>
                  ) : (
                    visiblePanels.map((p, idx) => (
                      <div
                        key={`free_${p.id}`}
                        ref={(el) => {
                          panelElRefs.current[p.id] = el;
                        }}
                        style={
                          p.width > 0 && p.height > 0
                            ? { aspectRatio: `${p.width} / ${p.height}` }
                            : undefined
                        }
                        className="relative w-full m-0 p-0 border-0 leading-none group overflow-hidden"
                      >
                        <TunnelImage
                          src={api.getStudio3PanelImageUrl(job.job_id, p.id, "original", 720, p.sha256?.slice(0, 6) || "")}
                          alt={`Panel ${idx + 1}`}
                          eager={idx < 3}
                          fillContainer={p.width > 0 && p.height > 0}
                          onLoad={syncFreeScrollSpan}
                          retryLabel={`Panel #${idx + 1} failed to load`}
                          className="w-full h-full object-cover block m-0 p-0 border-0 select-none"
                        />
                        <span className="pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity absolute top-1 left-1 px-1.5 py-0.5 rounded bg-black/70 text-[9px] font-mono text-white">
                          #{idx + 1}
                        </span>
                      </div>
                    ))
                  )}
                </div>
                {trimTopPct > 0 && (
                  <div
                    className="pointer-events-none absolute inset-x-0 top-0 bg-black/65 border-b-2 border-dashed border-cf-accent/80"
                    style={{ height: `${trimTopPct}%` }}
                  />
                )}
                {trimBottomPct > 0 && (
                  <div
                    className="pointer-events-none absolute inset-x-0 bottom-0 bg-black/65 border-t-2 border-dashed border-cf-accent/80"
                    style={{ height: `${trimBottomPct}%` }}
                  />
                )}
              </div>
            ) : pickerViewMode === "strip" ? (
              <div className="relative w-full h-full">
                <div
                  ref={frameScrollRef}
                  onScroll={syncStripScrollWindow}
                  className="w-full h-full overflow-y-auto [&::-webkit-scrollbar]:hidden p-0 m-0"
                  style={{ scrollbarWidth: "none" }}
                >
                  {loadingStrip && !stripManifest ? (
                    <div className="h-full flex flex-col items-center justify-center gap-2 text-xs text-cf-muted">
                      <Loader2 className="w-5 h-5 animate-spin text-cf-accent" />
                      <span>Building fast JPEG strip tiles...</span>
                    </div>
                  ) : !stripManifest || stripManifest.tiles.length === 0 ? (
                    <div className="h-full flex flex-col items-center justify-center gap-2 text-xs text-cf-dim text-center px-6">
                      <span>Could not build strip tiles. Try Free Crop mode (instant) or retry.</span>
                      <Button size="sm" variant="secondary" onClick={() => loadStrip(true)}>
                        <RefreshCw className="w-3.5 h-3.5" />
                        Rebuild Strip
                      </Button>
                    </div>
                  ) : (
                    stripManifest.tiles.map((tile, tIdx) => (
                      <div
                        key={tile.filename}
                        style={
                          tile.width > 0 && tile.height > 0
                            ? { aspectRatio: `${tile.width} / ${tile.height}` }
                            : undefined
                        }
                        className="w-full m-0 p-0 border-0 leading-none overflow-hidden bg-black/40"
                      >
                        <TunnelImage
                          src={api.getStudio3StripTileUrl(job.job_id, tile.filename, stripManifest.built_at)}
                          alt={tile.filename}
                          eager={tIdx < 2}
                          fillContainer={tile.width > 0 && tile.height > 0}
                          onLoad={syncStripScrollWindow}
                          retryLabel={`${tile.filename} failed to load`}
                          className="w-full h-full object-cover block m-0 p-0 border-0 select-none"
                        />
                      </div>
                    ))
                  )}
                </div>
                {trimTopPct > 0 && (
                  <div
                    className="pointer-events-none absolute inset-x-0 top-0 bg-black/65 border-b-2 border-dashed border-cf-accent/80"
                    style={{ height: `${trimTopPct}%` }}
                  />
                )}
                {trimBottomPct > 0 && (
                  <div
                    className="pointer-events-none absolute inset-x-0 bottom-0 bg-black/65 border-t-2 border-dashed border-cf-accent/80"
                    style={{ height: `${trimBottomPct}%` }}
                  />
                )}
              </div>
            ) : pickerViewMode === "selected" ? (
              <div className="w-full h-full overflow-y-auto [&::-webkit-scrollbar]:hidden space-y-2.5 p-2.5" style={{ scrollbarWidth: "none" }}>
                {!selection || selection.items.length === 0 ? (
                  <div className="h-full flex flex-col items-center justify-center gap-2 text-xs text-cf-dim text-center px-6">
                    <Eye className="w-6 h-6 text-cf-dim" />
                    <p>No panels selected yet. Switch to Continuous Strip or Split Panels to select scenes.</p>
                  </div>
                ) : (
                  selection.items.map((it, idx) => {
                    const isCurSel = activeItem?.panel_id === it.panel_id;
                    const slotDur = slots[idx]?.duration_s || it.min_duration_s;
                    return (
                      <div
                        key={`selview_${it.panel_id}_${idx}`}
                        onClick={() => setActiveItemPanelId(it.panel_id)}
                        className={`rounded-xl border overflow-hidden cursor-pointer transition ${
                          isCurSel ? "border-cf-accent ring-1 ring-cf-accent/60 bg-cf-moss/20" : "border-cf-border bg-cf-deep/80"
                        }`}
                      >
                        <div className="relative">
                          <TunnelImage
                            src={api.getStudio3PanelImageUrl(job.job_id, it.panel_id, "original", 720)}
                            alt={it.panel_id}
                            eager={idx < 3}
                            retryLabel={`Selected #${idx + 1} failed to load`}
                            className="w-full h-auto block"
                          />
                          <div className="absolute top-2 left-2 flex items-center gap-1.5">
                            <span className="px-2 py-0.5 rounded-full bg-[#c1fb79] text-[#08130c] text-[11px] font-bold">
                              #{idx + 1} · {slotDur.toFixed(1)}s
                            </span>
                            <span className="px-2 py-0.5 rounded-full bg-black/75 text-white text-[10px]">
                              {it.fit_mode}
                            </span>
                            {autoPickReasons[it.panel_id] && (
                              <span className="px-2 py-0.5 rounded-full bg-sky-500/85 text-white text-[10px] font-semibold">
                                ✨ {autoPickReasons[it.panel_id].reason}
                              </span>
                            )}
                          </div>
                          <div className="absolute top-2 right-2 flex items-center gap-1">
                            {autoPickReasons[it.panel_id]?.runner_ups?.length ? (
                              <button
                                type="button"
                                title="Preview & swap with runner-up scenes from the continuous strip"
                                disabled={swappingPid === it.panel_id}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleOpenSwapPicker(it.panel_id);
                                }}
                                className="px-2 py-0.5 rounded-full bg-sky-500/85 hover:bg-sky-400 text-white text-[10px] font-bold flex items-center gap-1 cursor-pointer disabled:opacity-50"
                              >
                                <Shuffle className="w-2.5 h-2.5" />
                                {swappingPid === it.panel_id ? "..." : "Swap"}
                              </button>
                            ) : null}
                            <button
                              type="button"
                              title="View full size"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedModalIdx(idx);
                              }}
                              className="p-1 rounded-full bg-black/75 text-white hover:text-cf-accent"
                            >
                              <Maximize2 className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              title="Remove from selection"
                              onClick={(e) => {
                                e.stopPropagation();
                                persistSelection(selection.items.filter((_, k) => k !== idx));
                              }}
                              className="p-1 rounded-full bg-black/75 text-white hover:text-cf-error"
                            >
                              <X className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                        {swapPickerPid === it.panel_id && autoPickReasons[it.panel_id]?.runner_ups?.length ? (
                          <div
                            className="p-2 bg-cf-panel border-t border-sky-500/45 space-y-1.5"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex items-center justify-between text-[10px] text-sky-300 font-semibold">
                              <span>Pick Runner-Up to Swap In</span>
                              <button
                                type="button"
                                onClick={() => setSwapPickerPid(null)}
                                className="text-cf-muted hover:text-white cursor-pointer"
                              >
                                Close
                              </button>
                            </div>
                            <div className="grid grid-cols-2 gap-1.5">
                              {(autoPickReasons[it.panel_id].runner_ups || []).map((ru, ruIdx) => {
                                const key = `${ru.y_start}_${ru.y_end}`;
                                const thumbSrc = swapPreviewUrls[key];
                                return (
                                  <button
                                    key={key}
                                    type="button"
                                    onClick={() => void handleSwapRunnerUp(it.panel_id, ruIdx)}
                                    className="rounded-lg overflow-hidden border border-cf-border hover:border-cf-accent bg-black text-left cursor-pointer transition"
                                  >
                                    {thumbSrc ? (
                                      <img
                                        src={thumbSrc}
                                        alt={`Runner-up ${ruIdx + 2}`}
                                        className="w-full aspect-[9/16] max-h-28 object-cover block"
                                      />
                                    ) : (
                                      <div className="w-full h-20 flex items-center justify-center text-[10px] text-cf-dim">
                                        {loadingSwapPreviews ? "Loading..." : `#${ruIdx + 2}`}
                                      </div>
                                    )}
                                    <div className="px-1.5 py-1 text-[9px] text-cf-text truncate">
                                      #{ruIdx + 2} · {ru.reason} ({ru.score.toFixed(1)})
                                    </div>
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        ) : null}
                        {it.narration_text && (
                          <div className="px-2.5 py-1.5 text-[11px] text-cf-text bg-black/50 border-t border-cf-border/60 line-clamp-2">
                            {it.narration_text}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            ) : (
              <div
                ref={frameScrollRef}
                className="w-full h-full overflow-y-auto [&::-webkit-scrollbar]:hidden space-y-2 p-2"
                style={{ scrollSnapType: "y proximity", scrollbarWidth: "none" }}
              >
                {visiblePanels.length === 0 ? (
                  <div className="h-full flex items-center justify-center text-xs text-cf-dim text-center px-6">
                    Fetch or upload a chapter first to pick panels inside this 9:16 frame.
                  </div>
                ) : (
                  visiblePanels.map((p, idx) => {
                    const isCur = idx === currentIdx;
                    const isSel = selectedIdsSet.has(p.id);
                    return (
                      <div
                        key={p.id}
                        data-pid={p.id}
                        ref={(el) => {
                          panelElRefs.current[p.id] = el;
                        }}
                        onClick={() => setCurrentIdx(idx)}
                        style={{
                          scrollSnapAlign: "center",
                          ...(p.width > 0 && p.height > 0
                            ? { aspectRatio: `${p.width} / ${p.height}` }
                            : {}),
                        }}
                        className={`relative w-full rounded-xl overflow-hidden transition-all cursor-pointer ${
                          isCur
                            ? "ring-2 ring-cf-accent shadow-[0_0_20px_-4px_rgba(193,251,121,0.55)]"
                            : "ring-1 ring-white/10 opacity-90 hover:opacity-100"
                        }`}
                      >
                        <TunnelImage
                          src={api.getStudio3PanelImageUrl(job.job_id, p.id, "original", 720, p.sha256?.slice(0, 6) || "")}
                          alt={`Panel ${idx + 1}`}
                          eager={idx < 3}
                          fillContainer={p.width > 0 && p.height > 0}
                          retryLabel={`Panel #${idx + 1} failed to load`}
                          className="w-full h-full object-cover block select-none"
                        />
                        {showOcrOrder &&
                          p.ocr_blocks &&
                          p.ocr_blocks.length > 0 &&
                          p.width > 0 &&
                          p.height > 0 &&
                          p.ocr_blocks.map((blk, bi) => {
                            if (!blk.bbox || blk.bbox.length < 4) return null;
                            const leftPct = Math.max(0, Math.min(92, (blk.bbox[0] / p.width) * 100));
                            const topPct = Math.max(0, Math.min(92, (blk.bbox[1] / p.height) * 100));
                            return (
                              <span
                                key={`ocr_${p.id}_${bi}`}
                                title={blk.text}
                                style={{ left: `${leftPct}%`, top: `${topPct}%` }}
                                className="pointer-events-none absolute w-5 h-5 rounded-full bg-amber-400 text-[#08130c] text-[10px] font-bold flex items-center justify-center shadow ring-1 ring-black/60"
                              >
                                {bi + 1}
                              </span>
                            );
                          })}
                        <div className="absolute top-2 left-2 flex flex-wrap items-center gap-1 max-w-[78%]">
                          <span className="px-2 py-0.5 rounded-full bg-black/75 text-[11px] font-medium text-white">
                            #{idx + 1}
                          </span>
                          {isSel && (
                            <span className="px-2 py-0.5 rounded-full bg-[#c1fb79] text-[#08130c] text-[11px] font-bold flex items-center gap-1">
                              <Check className="w-3 h-3" /> Selected
                            </span>
                          )}
                          {(p.is_promo_or_credit || p.is_duplicate) && (
                            <span
                              title={p.promo_reason || "Possible duplicate or credit/promo panel"}
                              className="px-2 py-0.5 rounded-full bg-amber-500/90 text-[#08130c] text-[10px] font-bold"
                            >
                              {p.is_duplicate ? "Dup" : "Promo"}
                            </span>
                          )}
                        </div>
                        <button
                          type="button"
                          title="Ignore ad/credit panel"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleSavePanelOcr(p.id, p.ocr_text || "", !p.ignored);
                          }}
                          className="absolute top-2 right-2 p-1 rounded-full bg-black/70 text-cf-muted hover:text-cf-error"
                        >
                          <EyeOff className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    );
                  })
                )}
              </div>
            )}
          </div>

          {/* Fixed Select Button + Shortcuts Bar under Frame */}
          <div className="w-full space-y-2.5">
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={pickerViewMode === "panels" && currentIdx <= 0}
                onClick={() =>
                  (pickerViewMode === "strip" || pickerViewMode === "free") && frameScrollRef.current
                    ? frameScrollRef.current.scrollBy({ top: -180, behavior: "smooth" })
                    : scrollToPanelIndex(currentIdx - 1)
                }
                title="Scroll Up (↑)"
              >
                <ArrowUp className="w-4 h-4" />
              </Button>
              <button
                type="button"
                disabled={
                  pickerViewMode === "free"
                    ? visiblePanels.length === 0 || capturing
                    : pickerViewMode === "strip"
                      ? !stripManifest || capturing
                      : pickerViewMode === "selected"
                        ? selectedCount === 0
                        : !currentPanel
                }
                onClick={(e) => {
                  e.currentTarget.blur();
                  if (pickerViewMode === "selected") {
                    setSelectedModalIdx(0);
                  } else {
                    handleToggleSelectCurrent();
                  }
                }}
                className={`flex-1 py-2.5 px-4 rounded-xl font-bold text-xs flex items-center justify-center gap-2 transition disabled:opacity-45 ${
                  pickerViewMode === "panels" && currentPanel && selectedIdsSet.has(currentPanel.id)
                    ? "bg-cf-moss border border-cf-accent text-cf-accent hover:bg-cf-error/20 hover:border-cf-error hover:text-cf-error"
                    : "bg-gradient-to-r from-[#c1fb79] to-[#72f5a8] text-[#08130c] shadow-[0_0_20px_-6px_rgba(193,251,121,0.75)] hover:brightness-105"
                }`}
              >
                {capturing ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : pickerViewMode === "selected" ? (
                  <Maximize2 className="w-4 h-4" />
                ) : (
                  <Check className="w-4 h-4" />
                )}
                <span>
                  {pickerViewMode === "free"
                    ? capturing
                      ? "Stitching Selected Slices..."
                      : "Capture This 9:16 View (Enter / Space)"
                    : pickerViewMode === "strip"
                      ? capturing
                        ? "Capturing Lossless View..."
                        : "Capture This 9:16 View (Enter / Space)"
                      : pickerViewMode === "selected"
                        ? `Open Selected Gallery Viewer (${selectedCount})`
                        : currentPanel && selectedIdsSet.has(currentPanel.id)
                          ? "Selected ✓ (Enter / Space to Remove)"
                          : currentPanel && currentPanel.width > 0 && currentPanel.height > currentPanel.width * 1.78
                            ? "Crop & Select Visible View Only (Enter / Space)"
                            : "Select This Panel (Enter / Space)"}
                </span>
              </button>
              <Button
                size="sm"
                variant="secondary"
                disabled={pickerViewMode === "panels" && currentIdx >= visiblePanels.length - 1}
                onClick={() =>
                  (pickerViewMode === "strip" || pickerViewMode === "free") && frameScrollRef.current
                    ? frameScrollRef.current.scrollBy({ top: 180, behavior: "smooth" })
                    : scrollToPanelIndex(currentIdx + 1)
                }
                title="Scroll Down (↓)"
              >
                <ArrowDown className="w-4 h-4" />
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={undoHistory.length === 0}
                onClick={handleUndoPick}
                title="Undo last pick (Esc)"
              >
                <Undo2 className="w-4 h-4" />
              </Button>
            </div>

            <div className="flex items-center justify-between text-[11px] text-cf-dim px-1">
              <label className="flex items-center gap-1.5 cursor-pointer text-cf-muted">
                <input
                  type="checkbox"
                  checked={selection?.auto_scroll_next ?? true}
                  onChange={(e) =>
                    selection && persistSelection(selection.items, { auto_scroll_next: e.target.checked })
                  }
                  className="accent-[#c1fb79]"
                />
                Auto-scroll to next panel after pick
              </label>
              <span>Keys: ↑/↓ scroll · Enter / Space select · Esc undo</span>
            </div>
          </div>
        </Card>

        {/* RIGHT: Narration Settings, Selected Panel Inspector, TTS & Render */}
        <Card className="lg:col-span-7 p-4 space-y-4">
          {/* 1. Narration & Voice Settings */}
          {selection && (
            <div className="p-3.5 rounded-xl bg-cf-deep/90 border border-cf-border space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-cf-text flex items-center gap-1.5">
                  <Sparkles className="w-4 h-4 text-cf-accent" />
                  Synced Narration &amp; Voice Pipeline
                </h3>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex p-0.5 rounded-lg bg-cf-panel border border-cf-border">
                    {([
                      { id: "en", label: "English" },
                      { id: "hi", label: "हिन्दी (Hindi)" },
                      { id: "hinglish", label: "Hinglish" },
                    ] as const).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => {
                          const patch: Partial<PickerSelectionDocument> = { language: opt.id };
                          if (opt.id === "hi" && selection.voice_id === "male_british") {
                            patch.voice_id = "male_deep";
                            toast.info("Switched to Hindi-tuned voice (Marcus · Deep).");
                          }
                          persistSelection(selection.items, patch);
                        }}
                        className={`px-2 py-0.5 rounded-md text-[10px] font-semibold transition cursor-pointer ${
                          selection.language === opt.id
                            ? "bg-cf-accent text-cf-accent-ink"
                            : "text-cf-muted hover:text-cf-text"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <span className="text-[11px] text-cf-dim">
                    {panels.filter((p) => !p.ignored).length} panels → {selectedCount} selected
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div>
                  <label className="text-[11px] text-cf-dim">Tone</label>
                  <select
                    value={selection.tone}
                    onChange={(e) =>
                      persistSelection(selection.items, { tone: e.target.value as Studio3PresetId })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    <option value="recap_narrator">Recap Narrator</option>
                    <option value="hype">Dramatic / Hype</option>
                    <option value="pov">POV Immersion</option>
                    <option value="villain">Villain</option>
                    <option value="emotional">Emotional</option>
                    <option value="comedy">Funny / Comedy</option>
                    <option value="mystery">Mystery</option>
                  </select>
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">Language</label>
                  <select
                    value={selection.language}
                    onChange={(e) => {
                      const nextLang = e.target.value as Studio3Language;
                      const patch: Partial<PickerSelectionDocument> = { language: nextLang };
                      if (nextLang === "hi" && selection.voice_id === "male_british") {
                        patch.voice_id = "male_deep";
                        toast.info("Switched to Hindi-tuned voice (Marcus · Deep).");
                      }
                      persistSelection(selection.items, patch);
                    }}
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    <option value="en">English</option>
                    <option value="hi">Hindi (हिन्दी — Devanagari)</option>
                    <option value="hinglish">Hinglish (Roman)</option>
                  </select>
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">Words / Panel</label>
                  <input
                    type="number"
                    min={6}
                    max={36}
                    value={selection.words_per_panel}
                    onChange={(e) =>
                      persistSelection(selection.items, {
                        words_per_panel: Math.max(6, Math.min(36, Number(e.target.value) || 16)),
                      })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">
                    Voice ({selection.language === "hi" ? "हिन्दी Tone" : selection.language === "hinglish" ? "Hinglish" : "English"})
                  </label>
                  <select
                    value={selection.enable_voice === false ? "none" : selection.voice_id}
                    onChange={(e) => {
                      const val = e.target.value;
                      if (val === "none") {
                        persistSelection(selection.items, { enable_voice: false });
                      } else {
                        persistSelection(selection.items, { enable_voice: true, voice_id: val });
                      }
                    }}
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    <option value="none">No Voice (Skip TTS · Music / Silent Only)</option>
                    {voices.length === 0 ? (
                      <option value={selection.voice_id}>{selection.voice_id}</option>
                    ) : (
                      <>
                        <optgroup label="Built-In Neural Voices (Auto / Kokoro)">
                          {voices
                            .filter((v) => !v.id.startsWith("heygen:") && !v.id.startsWith("fish:"))
                            .map((v) => (
                              <option key={v.id} value={v.id}>
                                {v.name} {v.tone_hint ? `· ${v.tone_hint}` : `(${v.gender})`}
                              </option>
                            ))}
                        </optgroup>
                        <optgroup label="HeyGen Voice Turbo (Free · OpenRouter)">
                          {voices
                            .filter((v) => v.id.startsWith("heygen:"))
                            .map((v) => (
                              <option key={v.id} value={v.id}>
                                {v.name} · {v.gender}
                              </option>
                            ))}
                        </optgroup>
                        <optgroup label="Fish Audio S3 Pro (Free · OpenRouter)">
                          {voices
                            .filter((v) => v.id.startsWith("fish:"))
                            .map((v) => (
                              <option key={v.id} value={v.id}>
                                {v.name} · {v.gender}
                              </option>
                            ))}
                        </optgroup>
                      </>
                    )}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs pt-1">
                <div>
                  <label className="text-[11px] text-cf-dim">AI Voice Model</label>
                  <select
                    value={selection.voice_engine || "auto"}
                    onChange={(e) => persistSelection(selection.items, { voice_engine: e.target.value })}
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    {engines.length === 0 ? (
                      <option value={selection.voice_engine || "auto"}>{selection.voice_engine || "auto"}</option>
                    ) : (
                      engines.map((eng) => (
                        <option key={eng.id} value={eng.id}>
                          {eng.name} ({eng.state})
                        </option>
                      ))
                    )}
                  </select>
                </div>
                <div>
                  <div className="flex items-center justify-between text-[11px] text-cf-dim">
                    <span>Voice Speed</span>
                    <span className="font-mono text-cf-accent">{(selection.voice_speed || 1.04).toFixed(2)}x</span>
                  </div>
                  <input
                    type="range"
                    min={0.75}
                    max={1.45}
                    step={0.05}
                    value={selection.voice_speed || 1.04}
                    onChange={(e) =>
                      setSelection({ ...selection, voice_speed: Number(e.target.value) })
                    }
                    onPointerUp={(e) =>
                      persistSelection(selection.items, {
                        voice_speed: Number((e.target as HTMLInputElement).value),
                      })
                    }
                    className="w-full accent-[#c1fb79] mt-2"
                  />
                </div>
                <div className="flex items-end gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={previewingVoice}
                    onClick={handleTestVoice}
                    className="flex-1"
                  >
                    {previewingVoice ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Volume2 className="w-3.5 h-3.5 text-cf-accent" />}
                    Test Voice
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={autoCasting || selectedCount === 0}
                    onClick={handleAutoCastVoices}
                    title="Auto-assign distinct character voices (Narrator / Hero / Female / Villain)"
                    className="flex-1"
                  >
                    {autoCasting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5 text-cf-accent" />}
                    Auto-Cast
                  </Button>
                </div>
              </div>

              {recoverableDraft && (
                <div className="px-3 py-2 rounded-xl bg-cf-moss/35 border border-cf-accent/45 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="text-cf-text">
                    Local autosaved narration draft found from{" "}
                    <span className="font-mono text-cf-accent">
                      {new Date(recoverableDraft.savedAt).toLocaleTimeString()}
                    </span>
                    .
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        const restoredItems = selection.items.map((it) =>
                          recoverableDraft.narrations[it.panel_id]
                            ? { ...it, narration_text: recoverableDraft.narrations[it.panel_id] }
                            : it
                        );
                        persistSelection(restoredItems, {
                          character_names:
                            recoverableDraft.characterNames || selection.character_names,
                          custom_instruction:
                            recoverableDraft.customInstruction || selection.custom_instruction,
                        });
                        setRecoverableDraft(null);
                        toast.success("Restored autosaved narration draft.");
                      }}
                      className="px-2.5 py-1 rounded-lg bg-cf-accent text-cf-accent-ink font-semibold cursor-pointer"
                    >
                      Restore Draft
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        clearStudio3Draft(job.job_id);
                        setRecoverableDraft(null);
                      }}
                      className="px-2 py-1 rounded-lg bg-cf-panel border border-cf-border text-cf-muted cursor-pointer"
                    >
                      Dismiss
                    </button>
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                <div>
                  <label className="text-[11px] text-cf-dim">
                    Character Names Glossary <span className="text-cf-accent">(auto-saved for series)</span>
                  </label>
                  <input
                    type="text"
                    value={selection.character_names || ""}
                    onChange={(e) =>
                      setSelection({ ...selection, character_names: e.target.value })
                    }
                    onBlur={(e) => {
                      saveSeriesGlossary(seriesKeyTitle, e.target.value);
                      persistSelection(selection.items, { character_names: e.target.value });
                    }}
                    placeholder="e.g. MC: Rael, Knight: Vance, Villain: Vex"
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">
                    Story Direction Note (Optional)
                  </label>
                  <input
                    type="text"
                    value={selection.custom_instruction || ""}
                    onChange={(e) =>
                      setSelection({ ...selection, custom_instruction: e.target.value })
                    }
                    onBlur={(e) =>
                      persistSelection(selection.items, { custom_instruction: e.target.value })
                    }
                    placeholder="e.g. Focus on betrayal & cliffhanger twist"
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
              </div>

              {/* Pronunciation Overrides (spoken phonetic replacement without altering captions) */}
              <div className="space-y-1.5 pt-0.5">
                <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-cf-dim font-medium">Pronunciation Dict (Optional):</span>
                  <input
                    type="text"
                    value={pronTerm}
                    onChange={(e) => setPronTerm(e.target.value)}
                    placeholder="Term (e.g. S-Rank)"
                    className="cf-input py-1 px-2 text-[11px] w-28 sm:w-32"
                  />
                  <span className="text-cf-dim">→</span>
                  <input
                    type="text"
                    value={pronSpoken}
                    onChange={(e) => setPronSpoken(e.target.value)}
                    placeholder="Spoken (e.g. एस रैंक)"
                    className="cf-input py-1 px-2 text-[11px] w-32 sm:w-36"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!pronTerm.trim() || !pronSpoken.trim()}
                    onClick={() => {
                      const nextDict = {
                        ...(selection.pronunciation_dict || {}),
                        [pronTerm.trim()]: pronSpoken.trim(),
                      };
                      persistSelection(selection.items, { pronunciation_dict: nextDict });
                      setPronTerm("");
                      setPronSpoken("");
                      toast.success("Saved pronunciation override.");
                    }}
                    className="h-7 px-2 text-[11px]"
                  >
                    Add
                  </Button>
                </div>
                {selection.pronunciation_dict && Object.keys(selection.pronunciation_dict).length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(selection.pronunciation_dict).map(([k, v]) => (
                      <span
                        key={k}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-cf-panel border border-cf-border text-[10px] font-mono text-cf-text"
                      >
                        {k} → <span className="text-cf-accent">{v}</span>
                        <button
                          type="button"
                          onClick={() => {
                            const nextDict = { ...(selection.pronunciation_dict || {}) };
                            delete nextDict[k];
                            persistSelection(selection.items, { pronunciation_dict: nextDict });
                          }}
                          className="text-cf-dim hover:text-cf-error cursor-pointer"
                          aria-label={`Remove ${k}`}
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-4 text-xs text-cf-muted">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selection.allow_spoilers}
                    onChange={(e) =>
                      persistSelection(selection.items, { allow_spoilers: e.target.checked })
                    }
                    className="accent-[#c1fb79]"
                  />
                  Allow Spoilers Beyond Selected Panels
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={selection.include_sfx_ocr}
                    onChange={(e) =>
                      persistSelection(selection.items, { include_sfx_ocr: e.target.checked })
                    }
                    className="accent-[#c1fb79]"
                  />
                  Include SFX in OCR
                </label>
              </div>

              <Button
                size="sm"
                disabled={narrating || selectedCount === 0}
                onClick={() => handleGenerateNarration(null)}
                className="w-full"
              >
                {narrating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5" />}
                {narrating
                  ? "Writing Synced Narration..."
                  : `Step 1: Generate Narration Script (${selectedCount} panels)`}
              </Button>

              {/* Step 2: Single-Card Back/Forth Script Reviewer (Arrow Keys ←/→ + Edit + AI Regen) */}
              {selection.items.length > 0 && (() => {
                const reviewItems = selection.items;
                const revIdx = Math.max(
                  0,
                  reviewItems.findIndex((row) => row.panel_id === activeItem?.panel_id)
                );
                const it = reviewItems[revIdx];
                const isRowRegen = regenPid === it.panel_id;
                const hasAudio = Boolean(it.audio_path && it.audio_duration_s > 0);
                const readyCount = reviewItems.filter((i) => !i.is_silent && i.narration_text.trim()).length;
                const stepReview = (delta: number) => {
                  const target = reviewItems[revIdx + delta];
                  if (target) setActiveItemPanelId(target.panel_id);
                };
                return (
                <div className="p-3 rounded-xl bg-cf-surface/50 border border-cf-border/80 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-cf-text">
                      Step 2: Review &amp; Edit Script ({readyCount}/{reviewItems.length} ready)
                    </span>
                    <div className="flex items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={revIdx <= 0}
                        onClick={() => stepReview(-1)}
                        title="Previous panel script (← Left Arrow)"
                        className="h-7 px-2"
                      >
                        <ChevronLeft className="w-3.5 h-3.5" />
                        Prev
                      </Button>
                      <select
                        value={it.panel_id}
                        onChange={(e) => setActiveItemPanelId(e.target.value)}
                        aria-label="Jump to panel script"
                        className="cf-input h-7 py-0 px-1.5 text-[11px] font-mono w-auto"
                      >
                        {reviewItems.map((row, ri) => (
                          <option key={`jmp_${row.panel_id}_${ri}`} value={row.panel_id}>
                            #{ri + 1}/{reviewItems.length} · {row.panel_id}
                          </option>
                        ))}
                      </select>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={revIdx >= reviewItems.length - 1}
                        onClick={() => stepReview(1)}
                        title="Next panel script (→ Right Arrow)"
                        className="h-7 px-2"
                      >
                        Next
                        <ChevronRight className="w-3.5 h-3.5" />
                      </Button>
                    </div>
                  </div>

                  <div className="text-[10px] font-mono text-cf-dim">
                    Tip: Press <strong className="text-cf-text">←</strong> / <strong className="text-cf-text">→</strong> arrow keys to flip through each panel script &amp; verify before generating voice.
                  </div>

                  <div className="p-2.5 rounded-lg border border-cf-accent/60 bg-cf-deep/90 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <TunnelImage
                          src={api.getStudio3PanelImageUrl(job.job_id, it.panel_id, "original", 140)}
                          alt={it.panel_id}
                          compact
                          eager
                          className="w-9 h-12 object-cover rounded border border-cf-border bg-black shrink-0"
                        />
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono font-semibold text-cf-text">
                              #{revIdx + 1} / {reviewItems.length} · {it.panel_id}
                            </span>
                            <span
                              className={`px-1.5 py-0.5 rounded text-[10px] font-mono ${
                                it.is_silent
                                  ? "bg-white/10 text-cf-dim"
                                  : hasAudio
                                    ? "bg-cf-moss text-cf-accent"
                                    : "bg-amber-500/15 text-amber-200"
                              }`}
                            >
                              {it.is_silent ? "Silent" : hasAudio ? `Voiced ${it.audio_duration_s.toFixed(1)}s` : "Needs Voice"}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1 text-[10px] font-mono text-cf-dim">
                            <span className="px-1.5 py-0.5 rounded bg-cf-surface border border-cf-border text-cf-text">
                              {it.speaker_name || "Narrator"}
                            </span>
                            <span className="px-1.5 py-0.5 rounded bg-cf-surface border border-cf-border text-cf-accent">
                              {it.emotion || "neutral"}
                            </span>
                            {it.voice_direction && (
                              <span className="truncate max-w-[200px] text-cf-muted">
                                “{it.voice_direction}”
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                      <label className="inline-flex items-center gap-1 text-[11px] text-cf-muted cursor-pointer">
                        <input
                          type="checkbox"
                          checked={it.is_silent}
                          onChange={(e) => handlePatchItem(it.panel_id, { is_silent: e.target.checked })}
                          className="accent-[#c1fb79]"
                        />
                        Silent
                      </label>
                    </div>

                    <textarea
                      rows={3}
                      disabled={it.is_silent}
                      value={it.narration_text}
                      onChange={(e) =>
                        setSelection((prev) =>
                          prev
                            ? {
                                ...prev,
                                items: prev.items.map((row) =>
                                  row.panel_id === it.panel_id
                                    ? { ...row, narration_text: e.target.value, audio_path: null, audio_duration_s: 0 }
                                    : row
                                ),
                              }
                            : prev
                        )
                      }
                      onBlur={(e) => handlePatchItem(it.panel_id, { narration_text: e.target.value })}
                      placeholder={it.is_silent ? "Silent visual beat" : "Review or edit narration line before generating voice..."}
                      className="cf-input text-xs py-2 leading-relaxed"
                    />

                    {!it.is_silent && (
                      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-1.5">
                        <input
                          type="text"
                          value={lineHints[it.panel_id] || ""}
                          onChange={(e) =>
                            setLineHints((prev) => ({ ...prev, [it.panel_id]: e.target.value }))
                          }
                          placeholder="Optional AI fix (e.g. 'Use name Rael', 'More dramatic')..."
                          className="cf-input py-1 text-[11px] flex-1"
                        />
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={isRowRegen}
                          onClick={() => handleGenerateNarration(it.panel_id, lineHints[it.panel_id])}
                          className="h-7 px-2.5 text-[11px] shrink-0"
                        >
                          {isRowRegen ? (
                            <Loader2 className="w-3 h-3 animate-spin" />
                          ) : (
                            <RefreshCw className="w-3 h-3 text-cf-accent" />
                          )}
                          AI Regen Line
                        </Button>
                      </div>
                    )}
                  </div>

                  <div className="cf-step-footer pt-1">
                    <Button
                      size="sm"
                      disabled={
                        voicing ||
                        selectedCount === 0 ||
                        selection.enable_voice === false ||
                        selection.voice_id === "none"
                      }
                      onClick={handleSynthesizeTts}
                      className="w-full"
                    >
                      {voicing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Mic className="w-3.5 h-3.5" />}
                      {selection.enable_voice === false || selection.voice_id === "none"
                        ? "Voice OFF (Skipped — Jump Straight to Render)"
                        : voicing
                          ? "Synthesizing Voice & Syncing Durations..."
                          : "Step 3: Generate Voice & Sync Durations"}
                    </Button>
                  </div>
                </div>
                );
              })()}
            </div>
          )}

          {/* 2. Per-Panel Inspector (click any thumbnail or step Back/Next inside Inspector) */}
          {activeItem && activePanelObj && selection ? (() => {
            const selItems = selection.items;
            const activeSelIdx = Math.max(
              0,
              selItems.findIndex((it) => it.panel_id === activeItem.panel_id)
            );
            const hasPrevSel = activeSelIdx > 0;
            const hasNextSel = activeSelIdx < selItems.length - 1;
            const stepInspectorPanel = (delta: number) => {
              const target = selItems[activeSelIdx + delta];
              if (target) setActiveItemPanelId(target.panel_id);
            };
            const prevSelItem = activeSelIdx > 0 ? selItems[activeSelIdx - 1] : null;
            const prevSelPanelObj = prevSelItem
              ? panels.find((p) => p.id === prevSelItem.panel_id) || null
              : null;
            const activePreviewImgUrl = api.getStudio3PanelImageUrl(
              job.job_id,
              activeItem.panel_id,
              "original",
              420,
              activePanelObj.sha256?.slice(0, 6) || ""
            );
            const prevPreviewImgUrl = prevSelItem
              ? api.getStudio3PanelImageUrl(
                  job.job_id,
                  prevSelItem.panel_id,
                  "original",
                  420,
                  prevSelPanelObj?.sha256?.slice(0, 6) || ""
                )
              : null;
            return (
            <div className="p-3.5 rounded-xl bg-cf-deep/90 border border-cf-border space-y-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <TunnelImage
                    src={api.getStudio3PanelImageUrl(job.job_id, activeItem.panel_id, "original", 120, activePanelObj.sha256?.slice(0, 6) || "")}
                    alt={activeItem.panel_id}
                    compact
                    eager
                    className="w-8 h-11 object-cover rounded border border-cf-border shrink-0 bg-black"
                  />
                  <div className="min-w-0">
                    <div className="font-semibold text-cf-text truncate">
                      Selected Panel Inspector · #{activeSelIdx + 1}/{selItems.length} ({activeItem.panel_id})
                    </div>
                    <div className="text-[11px] text-cf-accent tabular-nums">
                      {activeItem.audio_duration_s > 0
                        ? `Voice: ${activeItem.audio_duration_s.toFixed(2)}s → Slot: ${(Math.max(activeItem.min_duration_s, activeItem.audio_duration_s + 0.25)).toFixed(2)}s`
                        : `Min Slot: ${activeItem.min_duration_s.toFixed(1)}s`}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!hasPrevSel}
                    onClick={() => stepInspectorPanel(-1)}
                    title="Previous Selected Panel"
                    className="h-7 px-2"
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                    Prev
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!hasNextSel}
                    onClick={() => stepInspectorPanel(1)}
                    title="Next Selected Panel"
                    className="h-7 px-2"
                  >
                    Next
                    <ChevronRight className="w-3.5 h-3.5" />
                  </Button>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                <label className="inline-flex items-center gap-2 cursor-pointer text-[11px] font-medium text-cf-text bg-cf-surface/80 border border-cf-border rounded-lg px-2.5 py-1.5 hover:border-cf-accent/60">
                  <input
                    type="checkbox"
                    checked={autoRandomizeFx}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setAutoRandomizeFx(on);
                      if (on) {
                        handleRandomizeFx();
                      }
                    }}
                    className="accent-[#c1fb79]"
                  />
                  <span>Randomize Effects &amp; Transitions (No Consecutive Repeats)</span>
                </label>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={selItems.length === 0}
                    onClick={() => {
                      setShowBulkPanel((v) => {
                        const next = !v;
                        if (next && bulkTargets.length === 0) {
                          setBulkTargets(selItems.map((it) => it.panel_id));
                        }
                        return next;
                      });
                    }}
                    title="Apply one filter, effect, transition, fit mode, or duration to multiple selected panels at once"
                    className={`h-7 px-2.5 text-[11px] ${showBulkPanel ? "border-cf-accent text-cf-accent" : ""}`}
                  >
                    <Wand2 className="w-3 h-3 text-cf-accent" />
                    Apply to Multiple
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={selItems.length === 0}
                    onClick={handleRandomizeFx}
                    title="Re-roll non-repeating effects and transitions for all selected panels"
                    className="h-7 px-2.5 text-[11px]"
                  >
                    <Shuffle className="w-3 h-3 text-cf-accent" />
                    Shuffle All ({selItems.length})
                  </Button>
                </div>
              </div>

              {/* Bulk Apply Effects / Transitions / Fit / Duration to Multiple Selected Panels */}
              {showBulkPanel && (
                <div className="p-3 rounded-xl bg-cf-panel/90 border border-cf-accent/45 space-y-2.5 text-[11px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-cf-text">
                      Bulk Apply to Multiple Panels ({bulkTargets.filter((id) => selItems.some((s) => s.panel_id === id)).length}/{selItems.length} checked)
                    </span>
                    <div className="flex flex-wrap items-center gap-1">
                      <button
                        type="button"
                        onClick={() => setBulkTargets(selItems.map((it) => it.panel_id))}
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent cursor-pointer"
                      >
                        All
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setBulkTargets(selItems.filter((_, i) => i % 2 === 0).map((it) => it.panel_id))
                        }
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent cursor-pointer"
                      >
                        Odd
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setBulkTargets(selItems.filter((_, i) => i % 2 === 1).map((it) => it.panel_id))
                        }
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent cursor-pointer"
                      >
                        Even
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setBulkTargets(
                            selItems.slice(0, Math.ceil(selItems.length / 2)).map((it) => it.panel_id)
                          )
                        }
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent cursor-pointer"
                      >
                        1st Half
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setBulkTargets(
                            selItems.slice(Math.ceil(selItems.length / 2)).map((it) => it.panel_id)
                          )
                        }
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text hover:border-cf-accent cursor-pointer"
                      >
                        2nd Half
                      </button>
                      <button
                        type="button"
                        onClick={() => setBulkTargets([])}
                        className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-muted hover:text-cf-error cursor-pointer"
                      >
                        Clear
                      </button>
                    </div>
                  </div>

                  {/* Clickable panel selector chips */}
                  <div className="flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
                    {selItems.map((it, i) => {
                      const checked = bulkTargets.includes(it.panel_id);
                      return (
                        <button
                          key={`bulk_chk_${it.panel_id}`}
                          type="button"
                          onClick={() =>
                            setBulkTargets((prev) =>
                              prev.includes(it.panel_id)
                                ? prev.filter((id) => id !== it.panel_id)
                                : [...prev, it.panel_id]
                            )
                          }
                          className={`px-2 py-0.5 rounded-md border font-mono text-[10px] cursor-pointer transition ${
                            checked
                              ? "bg-cf-moss border-cf-accent text-cf-accent font-bold"
                              : "bg-cf-deep border-cf-border text-cf-muted hover:border-cf-accent/50"
                          }`}
                        >
                          {checked ? "✓ " : ""}#{i + 1}
                        </button>
                      );
                    })}
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                    <select
                      value={bulkFit}
                      onChange={(e) => setBulkFit(e.target.value as "" | PickerFitMode)}
                      className="cf-input py-1 text-[11px]"
                    >
                      <option value="">Fit: Keep</option>
                      {FIT_MODES.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label}
                        </option>
                      ))}
                    </select>
                    <select
                      value={bulkEffect}
                      onChange={(e) => setBulkEffect(e.target.value as "" | PickerEffectMode)}
                      className="cf-input py-1 text-[11px]"
                    >
                      <option value="">Effect: Keep</option>
                      {PICKER_EFFECTS.map((ef) => (
                        <option key={ef.id} value={ef.id}>
                          {ef.label}
                        </option>
                      ))}
                    </select>
                    <select
                      value={bulkTransition}
                      onChange={(e) => setBulkTransition(e.target.value as "" | Studio3TransitionEffect)}
                      className="cf-input py-1 text-[11px]"
                    >
                      <option value="">Transition: Keep</option>
                      {PICKER_TRANSITIONS.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.label}
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min={0.5}
                      max={15}
                      step={0.1}
                      value={bulkDuration}
                      onChange={(e) => setBulkDuration(e.target.value)}
                      placeholder="Dur (s)"
                      className="cf-input py-1 text-[11px]"
                    />
                    <select
                      value={bulkEmotion}
                      onChange={(e) => setBulkEmotion(e.target.value)}
                      className="cf-input py-1 text-[11px]"
                    >
                      <option value="">Tone: Keep</option>
                      <option value="neutral">Neutral</option>
                      <option value="hype">Hype (Fast + Punch)</option>
                      <option value="angry">Angry (Gritty + Fierce)</option>
                      <option value="shock">Shock / Reveal</option>
                      <option value="dramatic">Dramatic (Heavy + Epic)</option>
                      <option value="mystery">Mystery (Low + Tense)</option>
                      <option value="villain">Villain (Cold + Deep)</option>
                      <option value="whisper">Whisper (Hushed + Soft)</option>
                      <option value="sad">Sad (Slow + Fragile)</option>
                      <option value="emotional">Emotional (Heartfelt)</option>
                      <option value="comedy">Comedy / Sarcastic</option>
                    </select>
                  </div>

                  {(bulkFit || bulkEffect || bulkTransition) && (
                    <FxTransitionLivePreview
                      compact
                      currentImageUrl={activePreviewImgUrl}
                      prevImageUrl={prevPreviewImgUrl}
                      currentLabel={`#${activeSelIdx + 1}`}
                      prevLabel={prevSelItem ? `#${activeSelIdx}` : "Panel A"}
                      fitMode={(bulkFit || activeItem.fit_mode) as PickerFitMode}
                      effect={bulkEffect || activeItem.effect}
                      transition={bulkTransition || activeItem.transition_in}
                    />
                  )}

                  <div className="flex items-center justify-end gap-2">
                    <Button
                      size="sm"
                      disabled={
                        bulkApplying ||
                        bulkTargets.filter((id) => selItems.some((s) => s.panel_id === id)).length === 0
                      }
                      onClick={() => {
                        const validIds = bulkTargets.filter((id) =>
                          selItems.some((s) => s.panel_id === id)
                        );
                        handleApplyBulkPatch(validIds, {
                          ...(bulkFit ? { fit_mode: bulkFit } : {}),
                          ...(bulkEffect ? { effect: bulkEffect } : {}),
                          ...(bulkTransition ? { transition_in: bulkTransition } : {}),
                          ...(bulkDuration.trim() && Number(bulkDuration) >= 0.5
                            ? { min_duration_s: Number(bulkDuration) }
                            : {}),
                          ...(bulkEmotion ? { emotion: bulkEmotion } : {}),
                        });
                      }}
                    >
                      {bulkApplying ? (
                        <Loader2 className="w-3 h-3 animate-spin" />
                      ) : (
                        <Check className="w-3 h-3" />
                      )}
                      Apply to {bulkTargets.filter((id) => selItems.some((s) => s.panel_id === id)).length} Panel(s)
                    </Button>
                  </div>
                </div>
              )}

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div>
                  <div className="flex items-center justify-between">
                    <label className="text-[11px] text-cf-dim">Fit Mode</label>
                    <button
                      type="button"
                      disabled={bulkApplying || selItems.length < 2}
                      onClick={() =>
                        handleApplyBulkPatch(
                          selItems.map((it) => it.panel_id),
                          { fit_mode: activeItem.fit_mode }
                        )
                      }
                      title="Apply this Fit Mode to ALL selected panels"
                      className="text-[10px] text-cf-accent hover:underline cursor-pointer disabled:opacity-35"
                    >
                      All
                    </button>
                  </div>
                  <select
                    value={activeItem.fit_mode}
                    onChange={(e) =>
                      handlePatchItem(activeItem.panel_id, { fit_mode: e.target.value as PickerFitMode })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    {FIT_MODES.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <div className="flex items-center justify-between">
                    <label className="text-[11px] text-cf-dim">Effect</label>
                    <button
                      type="button"
                      disabled={bulkApplying || selItems.length < 2}
                      onClick={() =>
                        handleApplyBulkPatch(
                          selItems.map((it) => it.panel_id),
                          { effect: activeItem.effect }
                        )
                      }
                      title="Apply this Effect to ALL selected panels"
                      className="text-[10px] text-cf-accent hover:underline cursor-pointer disabled:opacity-35"
                    >
                      All
                    </button>
                  </div>
                  <select
                    value={activeItem.effect}
                    onChange={(e) =>
                      handlePatchItem(activeItem.panel_id, { effect: e.target.value as PickerEffectMode })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    {PICKER_EFFECTS.map((ef) => (
                      <option key={ef.id} value={ef.id}>
                        {ef.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <div className="flex items-center justify-between">
                    <label className="text-[11px] text-cf-dim">Transition In</label>
                    <button
                      type="button"
                      disabled={bulkApplying || selItems.length < 2}
                      onClick={() =>
                        handleApplyBulkPatch(
                          selItems.map((it) => it.panel_id),
                          { transition_in: activeItem.transition_in }
                        )
                      }
                      title="Apply this Transition to ALL selected panels"
                      className="text-[10px] text-cf-accent hover:underline cursor-pointer disabled:opacity-35"
                    >
                      All
                    </button>
                  </div>
                  <select
                    value={activeItem.transition_in}
                    onChange={(e) =>
                      handlePatchItem(activeItem.panel_id, {
                        transition_in: e.target.value as Studio3TransitionEffect,
                      })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    {PICKER_TRANSITIONS.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">Min Duration (s)</label>
                  <input
                    type="number"
                    min={0.5}
                    max={15}
                    step={0.1}
                    value={activeItem.min_duration_s}
                    onChange={(e) =>
                      handlePatchItem(activeItem.panel_id, {
                        min_duration_s: Math.max(0.5, Number(e.target.value) || 1.6),
                      })
                    }
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
              </div>

              {/* Live In-Browser Effect & Transition Preview */}
              <FxTransitionLivePreview
                currentImageUrl={activePreviewImgUrl}
                prevImageUrl={prevPreviewImgUrl}
                currentLabel={`#${activeSelIdx + 1} (${activeItem.panel_id})`}
                prevLabel={prevSelItem ? `#${activeSelIdx}` : "Panel A"}
                fitMode={activeItem.fit_mode}
                effect={activeItem.effect}
                transition={activeItem.transition_in}
              />

              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] text-cf-dim">
                    Panel OCR Text (Editable — narration uses edited text)
                  </label>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={savingOcr}
                    onClick={() => handleSavePanelOcr(activePanelObj.id, activePanelObj.ocr_text || "")}
                  >
                    Save OCR
                  </Button>
                </div>
                <textarea
                  rows={2}
                  value={activePanelObj.ocr_text || ""}
                  onChange={(e) =>
                    setPanels((prev) =>
                      prev.map((p) => (p.id === activePanelObj.id ? { ...p, ocr_text: e.target.value } : p))
                    )
                  }
                  placeholder="OCR text extracted from this panel..."
                  className="cf-input text-xs py-1.5"
                />
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <label className="flex items-center gap-2 text-[11px] text-cf-dim">
                    <span>Panel Narration (Synced strictly to this panel)</span>
                    <label className="inline-flex items-center gap-1 text-cf-muted cursor-pointer">
                      <input
                        type="checkbox"
                        checked={activeItem.is_silent}
                        onChange={(e) =>
                          handlePatchItem(activeItem.panel_id, { is_silent: e.target.checked })
                        }
                        className="accent-[#c1fb79]"
                      />
                      Silent panel
                    </label>
                  </label>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={regenPid === activeItem.panel_id || activeItem.is_silent}
                    onClick={() => handleGenerateNarration(activeItem.panel_id, lineHints[activeItem.panel_id])}
                  >
                    {regenPid === activeItem.panel_id ? (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    ) : (
                      <RefreshCw className="w-3 h-3" />
                    )}
                    Regenerate this one
                  </Button>
                </div>
                <textarea
                  rows={2}
                  disabled={activeItem.is_silent}
                  value={activeItem.narration_text}
                  onChange={(e) =>
                    setSelection((prev) =>
                      prev
                        ? {
                            ...prev,
                            items: prev.items.map((it) =>
                              it.panel_id === activeItem.panel_id
                                ? { ...it, narration_text: e.target.value }
                                : it
                            ),
                          }
                        : prev
                    )
                  }
                  onBlur={(e) => handlePatchItem(activeItem.panel_id, { narration_text: e.target.value })}
                  placeholder={activeItem.is_silent ? "Silent visual beat" : "Generated narration line..."}
                  className="cf-input text-xs py-1.5"
                />
                {/* Multi-Voice Quote Override, Per-Panel Emotion & Dual-Script Caption */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1">
                  <div>
                    <label className="text-[10px] text-cf-dim">Voice Override (Quotes)</label>
                    <select
                      value={activeItem.voice_override || ""}
                      onChange={(e) =>
                        handlePatchItem(activeItem.panel_id, { voice_override: e.target.value })
                      }
                      className="cf-input py-1 text-[11px] mt-0.5"
                    >
                      <option value="">Narrator Default</option>
                      <optgroup label="Built-In Neural">
                        {voices
                          .filter((v) => !v.id.startsWith("heygen:") && !v.id.startsWith("fish:"))
                          .map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.name}
                            </option>
                          ))}
                      </optgroup>
                      <optgroup label="HeyGen Free (10 Voices)">
                        {voices
                          .filter((v) => v.id.startsWith("heygen:"))
                          .map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.name}
                            </option>
                          ))}
                      </optgroup>
                      <optgroup label="Fish Audio Free (10 Personas)">
                        {voices
                          .filter((v) => v.id.startsWith("fish:"))
                          .map((v) => (
                            <option key={v.id} value={v.id}>
                              {v.name}
                            </option>
                          ))}
                      </optgroup>
                    </select>
                  </div>
                  <div>
                    <label className="text-[10px] text-cf-dim">Mood / Pacing</label>
                    <select
                      value={activeItem.emotion || "neutral"}
                      onChange={(e) =>
                        handlePatchItem(activeItem.panel_id, { emotion: e.target.value })
                      }
                      className="cf-input py-1 text-[11px] mt-0.5"
                    >
                      <option value="neutral">Neutral</option>
                      <option value="hype">Hype (Fast + Punch)</option>
                      <option value="angry">Angry (Gritty + Fierce)</option>
                      <option value="shock">Shock / Reveal</option>
                      <option value="dramatic">Dramatic (Heavy + Epic)</option>
                      <option value="mystery">Mystery (Low + Tense)</option>
                      <option value="villain">Villain (Cold + Deep)</option>
                      <option value="whisper">Whisper (Hushed + Soft)</option>
                      <option value="sad">Sad (Slow + Fragile)</option>
                      <option value="emotional">Emotional (Heartfelt)</option>
                      <option value="comedy">Comedy / Sarcastic</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[10px] text-cf-dim">Caption Override (Dual-Script)</label>
                    <input
                      type="text"
                      value={activeItem.caption_text || ""}
                      onChange={(e) =>
                        setSelection((prev) =>
                          prev
                            ? {
                                ...prev,
                                items: prev.items.map((it) =>
                                  it.panel_id === activeItem.panel_id
                                    ? { ...it, caption_text: e.target.value }
                                    : it
                                ),
                              }
                            : prev
                        )
                      }
                      onBlur={(e) =>
                        handlePatchItem(activeItem.panel_id, { caption_text: e.target.value })
                      }
                      placeholder="Optional Roman Hinglish screen text"
                      className="cf-input py-1 text-[11px] mt-0.5"
                    />
                  </div>
                </div>
                {/* Character Speaker Lock + Per-Line Acting Direction */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <div>
                    <label className="text-[10px] text-cf-dim">Character / Speaker</label>
                    <input
                      type="text"
                      value={activeItem.speaker_name || "Narrator"}
                      onChange={(e) =>
                        setSelection((prev) =>
                          prev
                            ? {
                                ...prev,
                                items: prev.items.map((it) =>
                                  it.panel_id === activeItem.panel_id
                                    ? { ...it, speaker_name: e.target.value }
                                    : it
                                ),
                              }
                            : prev
                        )
                      }
                      onBlur={(e) =>
                        handlePatchItem(activeItem.panel_id, { speaker_name: e.target.value })
                      }
                      placeholder="Narrator, Hero, Villain..."
                      className="cf-input py-1 text-[11px] mt-0.5"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="text-[10px] text-cf-dim">
                      Acting / Delivery Direction <span className="text-cf-muted">(Fish S3 Pro reads directly)</span>
                    </label>
                    <input
                      type="text"
                      value={activeItem.voice_direction || ""}
                      onChange={(e) =>
                        setSelection((prev) =>
                          prev
                            ? {
                                ...prev,
                                items: prev.items.map((it) =>
                                  it.panel_id === activeItem.panel_id
                                    ? { ...it, voice_direction: e.target.value }
                                    : it
                                ),
                              }
                            : prev
                        )
                      }
                      onBlur={(e) =>
                        handlePatchItem(activeItem.panel_id, { voice_direction: e.target.value })
                      }
                      placeholder="e.g. cold mocking smirk, slow pause / breathless panic whisper"
                      className="cf-input py-1 text-[11px] mt-0.5"
                    />
                  </div>
                </div>
              </div>
            </div>
            );
          })() : (
            <div className="p-6 rounded-xl border border-dashed border-cf-border text-center text-xs text-cf-muted">
              Scroll inside the 9:16 frame on the left and press <strong>Enter</strong> or <strong>Select This Panel</strong> to build your reel timeline.
            </div>
          )}

          {/* 3. Studio 1 Full Captions (Styles, Fonts, Sizes & Live Preview), Music, Hook & Render Actions */}
          {selection && (
            <div className="p-3.5 rounded-xl bg-cf-deep/90 border border-cf-border space-y-3.5 text-xs">
              <div className="p-3 rounded-xl bg-cf-surface/45 border border-cf-border/80 space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <div>
                    <label className="text-[11px] text-cf-dim">Caption Style (Studio 1 Presets)</label>
                    <select
                      value={selection.burn_captions === false ? "none" : selection.caption_style}
                      onChange={(e) => {
                        const nextStyle = e.target.value as Studio3CaptionStyleMode;
                        const styleMeta = getCaptionStyleMeta(nextStyle);
                        const defaultFont =
                          nextStyle === "beast_slam"
                            ? "Impact"
                            : nextStyle === "serif_editorial"
                              ? "Georgia"
                              : nextStyle === "retro_arcade"
                                ? "Consolas"
                                : nextStyle === "glass_box"
                                  ? "Segoe UI"
                                  : nextStyle === "neon_cyber"
                                    ? "Trebuchet MS"
                                    : nextStyle === "creator_mint" || nextStyle === "neon_lime"
                                      ? "Segoe UI Black"
                                      : "Arial Black";
                        persistSelection(selection.items, {
                          caption_style: nextStyle,
                          burn_captions: nextStyle !== "none",
                          ...(nextStyle !== "none"
                            ? {
                                caption_font_name: defaultFont,
                                caption_font_size: styleMeta?.defaultFontSize ?? selection.caption_font_size ?? null,
                              }
                            : {}),
                        });
                      }}
                      className="cf-input py-1.5 text-xs mt-0.5"
                    >
                      {(["Trending Pop", "Box & Neon", "Classic", "Minimal"] as const).map((grp) => (
                        <optgroup key={grp} label={grp}>
                          {CAPTION_STYLE_OPTIONS.filter((s) => s.group === grp).map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.label}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                      <optgroup label="Studio 3 Extras">
                        <option value="karaoke">Karaoke Highlight</option>
                        <option value="word_pop">Word-by-Word Pop</option>
                        <option value="chunk_2_4">2-4 Word Chunks</option>
                        <option value="impact_shake">Shake on Impact</option>
                        <option value="typewriter">Typewriter Reveal</option>
                      </optgroup>
                      <option value="none">No Captions (Fast · Skip Word-Align STT)</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] text-cf-dim">Font Family</label>
                    <select
                      disabled={selection.burn_captions === false || selection.caption_style === "none"}
                      value={selection.caption_font_name || "Arial Black"}
                      onChange={(e) =>
                        persistSelection(selection.items, {
                          caption_font_name: e.target.value,
                        })
                      }
                      className="cf-input py-1.5 text-xs mt-0.5 disabled:opacity-45"
                    >
                      {PICKER_CAPTION_FONTS.map((f) => (
                        <option key={f} value={f}>
                          {f}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="text-[11px] text-cf-dim">Safe Zone Position</label>
                    <select
                      disabled={selection.burn_captions === false || selection.caption_style === "none"}
                      value={selection.caption_position || "bottom_safe"}
                      onChange={(e) =>
                        persistSelection(selection.items, {
                          caption_position: e.target.value as "bottom_safe" | "middle" | "top_safe",
                        })
                      }
                      className="cf-input py-1.5 text-xs mt-0.5 disabled:opacity-45"
                    >
                      <option value="bottom_safe">Bottom Safe (Shorts UI)</option>
                      <option value="middle">Center Screen</option>
                      <option value="top_safe">Top Safe Margin</option>
                    </select>
                  </div>
                </div>

                {(() => {
                  const capsOff = selection.burn_captions === false || selection.caption_style === "none";
                  if (capsOff) {
                    return (
                      <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border text-[11px] text-cf-accent font-mono">
                        Captions OFF — Whisper word-alignment STT and subtitle burning are skipped for fastest rendering.
                      </div>
                    );
                  }
                  const meta = getCaptionStyleMeta(selection.caption_style) || {
                    id: selection.caption_style,
                    label: "Karaoke Highlight",
                    group: "Classic" as const,
                    sample: "WATCH WHAT HAPPENS NEXT",
                    defaultFontSize: 56,
                    primaryHex: "#FFFFFF",
                    accentHex: "#C1FB79",
                    uppercase: selection.caption_style === "impact_shake",
                  };
                  const effFont = selection.caption_font_name || "Arial Black";
                  const effSize = selection.caption_font_size ?? meta.defaultFontSize;
                  const activeSampleText =
                    (activeItem?.caption_text || activeItem?.narration_text || "").trim() ||
                    (selection.language === "hi" ? "आगे जो हुआ किसी ने नहीं सोचा" : meta.sample);
                  const previewBackdropPanel = activePanelObj || currentPanel || visiblePanels[0] || null;
                  const previewBackdropUrl = previewBackdropPanel
                    ? api.getStudio3PanelImageUrl(
                        job.job_id,
                        previewBackdropPanel.id,
                        "original",
                        420,
                        previewBackdropPanel.sha256?.slice(0, 6) || ""
                      )
                    : null;
                  const quickSizes: { label: string; value: number | null }[] = [
                    { label: "Auto", value: null },
                    { label: "S 38", value: 38 },
                    { label: "M 48", value: 48 },
                    { label: "L 58", value: 58 },
                    { label: "XL 70", value: 70 },
                  ];
                  return (
                    <div className="p-2.5 rounded-lg bg-cf-deep/90 border border-cf-border space-y-2.5">
                      <div className="flex items-center justify-between gap-2 text-[10px] font-mono uppercase tracking-wider text-cf-dim">
                        <span>Live Caption Preview · {effFont}</span>
                        <span className="text-cf-accent tabular-nums">
                          {selection.caption_font_size ? `Custom · ${effSize}px` : `Auto · ${effSize}px`}
                        </span>
                      </div>

                      {/* Real 9:16 Simulated Android Phone Screen Preview */}
                      <AndroidCaptionPreview
                        sampleText={activeSampleText}
                        fontName={effFont}
                        fontSizePx={effSize}
                        position={(selection.caption_position || "bottom_safe") as "bottom_safe" | "middle" | "top_safe"}
                        primaryColor={meta.primaryHex}
                        highlightColor={meta.accentHex}
                        backgroundUrl={previewBackdropUrl}
                        boxBg={meta.boxBg}
                        glowHex={meta.glowHex}
                        uppercase={meta.uppercase}
                        italic={meta.italic}
                        mono={meta.mono}
                        serif={meta.serif}
                      />

                      <div className="flex flex-wrap items-center gap-1.5">
                        {quickSizes.map((sz) => {
                          const isSelected = (selection.caption_font_size ?? null) === sz.value;
                          return (
                            <button
                              key={sz.label}
                              type="button"
                              onClick={() =>
                                persistSelection(selection.items, {
                                  caption_font_size: sz.value,
                                })
                              }
                              className={`px-2 py-0.5 rounded text-[10px] font-mono border transition cursor-pointer ${
                                isSelected
                                  ? "bg-cf-accent text-[#08130c] border-cf-accent font-bold"
                                  : "bg-cf-surface border-cf-border text-cf-muted hover:text-cf-text"
                              }`}
                            >
                              {sz.label}
                            </button>
                          );
                        })}
                        <div className="flex-1 min-w-[120px] flex items-center gap-2 pl-1">
                          <input
                            type="range"
                            min={28}
                            max={96}
                            step={2}
                            value={effSize}
                            onChange={(e) => {
                              const nextSz = Number(e.target.value);
                              setSelection({ ...selection, caption_font_size: nextSz });
                            }}
                            onMouseUp={(e) =>
                              persistSelection(selection.items, {
                                caption_font_size: Number((e.target as HTMLInputElement).value),
                              })
                            }
                            onTouchEnd={(e) =>
                              persistSelection(selection.items, {
                                caption_font_size: Number((e.target as HTMLInputElement).value),
                              })
                            }
                            className="w-full accent-[#c1fb79]"
                          />
                        </div>
                      </div>
                    </div>
                  );
                })()}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div>
                  <div className="flex items-center justify-between gap-1">
                    <label className="text-[11px] text-cf-dim">Background Music</label>
                    <button
                      type="button"
                      onClick={() => {
                        const counts: Record<string, number> = {};
                        for (const it of selection.items) {
                          const em = (it.emotion || "neutral").toLowerCase();
                          counts[em] = (counts[em] || 0) + 1;
                        }
                        const dominant =
                          Object.entries(counts).sort((a, b) => b[1] - a[1])[0]?.[0] || "neutral";
                        const matched =
                          dominant === "villain" || dominant === "mystery"
                            ? "cinematic_pad"
                            : dominant === "emotional" || dominant === "comedy"
                              ? "lofi_chill"
                              : "hype_beat";
                        persistSelection(selection.items, { music_track: matched });
                        toast.info(`Matched BGM "${matched}" for mood: ${dominant}.`);
                      }}
                      className="text-[10px] text-cf-accent hover:underline cursor-pointer"
                    >
                      Auto-Match Mood
                    </button>
                  </div>
                  <select
                    value={selection.music_track}
                    onChange={(e) => persistSelection(selection.items, { music_track: e.target.value })}
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    <option value="hype_beat">Hype Beat (Ducked)</option>
                    <option value="cinematic_pad">Cinematic Tension</option>
                    <option value="lofi_chill">Lofi Chill</option>
                    <option value="none">No Music</option>
                  </select>
                </div>
                <div>
                  <label className="text-[11px] text-cf-dim">Intro Hook Text (Optional)</label>
                  <input
                    type="text"
                    value={selection.hook_text}
                    onChange={(e) =>
                      setSelection({ ...selection, hook_text: e.target.value })
                    }
                    onBlur={(e) => persistSelection(selection.items, { hook_text: e.target.value })}
                    placeholder="e.g. Watch what happens..."
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
                <div className="sm:col-span-2">
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-[11px] text-cf-dim">
                      Outro End-Card Overlay (final 1.8s, optional)
                    </label>
                    <button
                      type="button"
                      onClick={() => {
                        const kit = getBrandKit();
                        if (!kit.defaultOutroText && !kit.channelName) {
                          toast.info("Set your Channel Brand Kit inside the Header Diagnostics modal first.");
                          return;
                        }
                        const outro = kit.defaultOutroText || `Follow ${kit.channelName} for Part 2!`;
                        setSelection({ ...selection, outro_text: outro });
                        persistSelection(selection.items, { outro_text: outro });
                        toast.success("Applied saved Brand Kit outro!");
                      }}
                      className="text-[10px] text-cf-accent hover:underline cursor-pointer"
                    >
                      Apply Brand Kit
                    </button>
                  </div>
                  <input
                    type="text"
                    value={selection.outro_text || ""}
                    onChange={(e) =>
                      setSelection({ ...selection, outro_text: e.target.value })
                    }
                    onBlur={(e) => persistSelection(selection.items, { outro_text: e.target.value })}
                    placeholder="e.g. Follow for Part 2!"
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center pt-1">
                <div>
                  <label className="text-[11px] text-cf-dim">Color Look</label>
                  <select
                    value={selection.color_look || "none"}
                    onChange={(e) => persistSelection(selection.items, { color_look: e.target.value })}
                    className="cf-input py-1.5 text-xs mt-0.5"
                  >
                    <option value="none">Original Colors</option>
                    <option value="cinematic">Cinematic Punch</option>
                    <option value="high_contrast">Manga High Contrast</option>
                    <option value="noir_bw">Noir Ink B&amp;W</option>
                    <option value="cool_cyber">Cool Cyber Manhwa</option>
                    <option value="cyberpunk">Cyberpunk Neon</option>
                    <option value="teal_orange">Teal &amp; Orange</option>
                    <option value="vibrant">Vibrant Action</option>
                    <option value="neon_punch">Neon Solo Punch</option>
                    <option value="moody_dark">Moody Dark Thriller</option>
                    <option value="horror">Dark Horror Desaturated</option>
                    <option value="bleach_bypass">Bleach Bypass</option>
                    <option value="fade_matte">Faded Film Matte</option>
                    <option value="warm_gold">Golden Hour Warmth</option>
                    <option value="cold_blue">Cold Moonlight Blue</option>
                    <option value="sepia">Vintage Sepia</option>
                    <option value="pastel">Soft Pastel Romance</option>
                    <option value="vhs">Retro 90s VHS</option>
                    <option value="polaroid">Polaroid Instant</option>
                    <option value="sketch">Ink Sketch Edges</option>
                  </select>
                </div>
                <label className="flex items-center gap-1.5 cursor-pointer text-cf-muted pt-3">
                  <input
                    type="checkbox"
                    checked={selection.enable_sfx ?? true}
                    onChange={(e) => persistSelection(selection.items, { enable_sfx: e.target.checked })}
                    className="accent-[#c1fb79]"
                  />
                  Auto SFX Pops (Boom / Whoosh)
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer text-cf-muted pt-3">
                  <input
                    type="checkbox"
                    checked={selection.speed_lines ?? false}
                    onChange={(e) => persistSelection(selection.items, { speed_lines: e.target.checked })}
                    className="accent-[#c1fb79]"
                  />
                  Anime Speed Lines Overlay
                </label>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 text-xs items-center">
                <div>
                  <label className="text-[11px] text-cf-dim">Channel Watermark (auto-uses Brand Kit)</label>
                  <input
                    type="text"
                    value={selection.watermark_text ?? getBrandKit().watermarkHandle ?? ""}
                    onChange={(e) =>
                      setSelection({ ...selection, watermark_text: e.target.value })
                    }
                    onBlur={(e) =>
                      persistSelection(selection.items, { watermark_text: e.target.value.trim() })
                    }
                    placeholder="@YourChannel"
                    className="cf-input py-1.5 text-xs mt-0.5"
                  />
                </div>
                <label className="flex items-center gap-1.5 cursor-pointer text-cf-muted pt-3">
                  <input
                    type="checkbox"
                    checked={selection.progress_bar ?? true}
                    onChange={(e) =>
                      persistSelection(selection.items, { progress_bar: e.target.checked })
                    }
                    className="accent-[#c1fb79]"
                  />
                  Shorts Retention Progress Bar
                </label>
              </div>

              {/* Side-by-Side Before/After Color Grade Compare Slider (PC + Mobile) */}
              {selection.color_look && selection.color_look !== "none" && (activePanelObj || currentPanel || visiblePanels[0] || panels[0]) && (() => {
                const samplePan = activePanelObj || currentPanel || visiblePanels[0] || panels[0];
                const sampleUrl = api.getStudio3PanelImageUrl(
                  job.job_id,
                  samplePan.id,
                  "original",
                  420,
                  samplePan.sha256?.slice(0, 6) || ""
                );
                const cssFilterMap: Record<string, string> = {
                  cinematic: "contrast(1.16) saturate(1.18)",
                  high_contrast: "contrast(1.38) brightness(1.03)",
                  noir_bw: "grayscale(1) contrast(1.32)",
                  cool_cyber: "hue-rotate(15deg) contrast(1.15) saturate(1.25)",
                  cyberpunk: "hue-rotate(-18deg) saturate(1.55) contrast(1.18)",
                  teal_orange: "contrast(1.15) saturate(1.28) sepia(0.14)",
                  vibrant: "saturate(1.48) contrast(1.08)",
                  neon_punch: "saturate(1.6) contrast(1.22)",
                  moody_dark: "brightness(0.84) contrast(1.24) saturate(0.85)",
                  horror: "saturate(0.45) contrast(1.3) brightness(0.82)",
                  bleach_bypass: "saturate(0.55) contrast(1.38)",
                  fade_matte: "contrast(0.88) brightness(1.06) saturate(0.86)",
                  warm_gold: "sepia(0.28) saturate(1.28) brightness(1.03)",
                  cold_blue: "hue-rotate(25deg) brightness(0.95) saturate(0.9)",
                  sepia: "sepia(0.82) contrast(1.06)",
                  pastel: "brightness(1.08) saturate(0.78) contrast(0.92)",
                  vhs: "sepia(0.18) contrast(1.12) saturate(1.22)",
                  polaroid: "sepia(0.22) contrast(1.08) brightness(1.05)",
                  sketch: "grayscale(1) contrast(1.85) brightness(1.1)",
                };
                const filterCss = cssFilterMap[selection.color_look] || "contrast(1.1)";
                return (
                  <div className="p-2.5 rounded-xl bg-cf-deep border border-cf-border space-y-1.5">
                    <div className="flex items-center justify-between text-[10px] font-mono text-cf-dim">
                      <span>Before (Original)</span>
                      <span className="text-cf-accent">After ({selection.color_look})</span>
                    </div>
                    <div className="relative h-44 sm:h-36 w-full rounded-lg overflow-hidden bg-black select-none">
                      <div className="absolute inset-0">
                        <TunnelImage
                          src={sampleUrl}
                          alt="Original"
                          compact
                          eager
                          fillContainer
                          className="w-full h-full object-cover"
                        />
                      </div>
                      <div
                        className="absolute inset-0"
                        style={{
                          filter: filterCss,
                          clipPath: `inset(0 0 0 ${gradeSplitPct}%)`,
                        }}
                      >
                        <TunnelImage
                          src={sampleUrl}
                          alt="Graded"
                          compact
                          eager
                          fillContainer
                          className="w-full h-full object-cover"
                        />
                      </div>
                      <div
                        className="pointer-events-none absolute inset-y-0 w-0.5 bg-cf-accent shadow z-10"
                        style={{ left: `${gradeSplitPct}%` }}
                      />
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={gradeSplitPct}
                      onChange={(e) => setGradeSplitPct(Number(e.target.value))}
                      className="w-full accent-[#c1fb79]"
                      aria-label="Compare original and color graded frame"
                    />
                  </div>
                );
              })()}

              {job.status === "failed" && job.error && (
                <div className="p-2.5 rounded-lg bg-cf-error/10 border border-cf-error/45 text-[11px] text-cf-error space-y-0.5">
                  <div className="font-semibold">Render Failed</div>
                  <div className="break-words opacity-90">{job.error}</div>
                </div>
              )}

              {job.status === "rendering" && (
                <div className="p-2 rounded-lg bg-black/50 border border-cf-accent/30 space-y-1 text-[11px]">
                  <div className="flex items-center justify-between text-cf-accent">
                    <span>{job.stage_message || "Rendering synced MP4..."}</span>
                    <span className="tabular-nums">{Math.round((job.progress || 0) * 100)}%</span>
                  </div>
                  <div className="w-full h-1.5 rounded-full bg-white/10 overflow-hidden">
                    <div
                      className="h-full bg-gradient-to-r from-[#c1fb79] to-[#72f5a8] transition-all duration-300"
                      style={{ width: `${Math.max(4, Math.min(100, Math.round((job.progress || 0) * 100)))}%` }}
                    />
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 pb-1">
                <div className="flex flex-wrap items-center gap-3 text-[11px]">
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-cf-text">
                    <input
                      type="checkbox"
                      checked={selection.enable_voice !== false && selection.voice_id !== "none"}
                      onChange={(e) => {
                        const on = e.target.checked;
                        persistSelection(selection.items, {
                          enable_voice: on,
                          ...(on && selection.voice_id === "none" ? { voice_id: "male_deep" } : {}),
                        });
                      }}
                      className="accent-[#c1fb79]"
                    />
                    <span>{selection.enable_voice === false || selection.voice_id === "none" ? "No Voice (OFF)" : "Voice ON"}</span>
                  </label>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer text-cf-text">
                    <input
                      type="checkbox"
                      checked={selection.burn_captions !== false && selection.caption_style !== "none"}
                      onChange={(e) => {
                        const on = e.target.checked;
                        persistSelection(selection.items, {
                          burn_captions: on,
                          caption_style: on
                            ? selection.caption_style === "none"
                              ? "karaoke"
                              : selection.caption_style
                            : "none",
                        });
                      }}
                      className="accent-[#c1fb79]"
                    />
                    <span>{selection.burn_captions === false || selection.caption_style === "none" ? "No Captions (OFF)" : "Captions ON"}</span>
                  </label>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    persistSelection(selection.items, {
                      enable_voice: false,
                      burn_captions: false,
                      caption_style: "none",
                    });
                    toast.success("Set to No Voice + No Captions — ready to render!");
                  }}
                  className="text-[10px] font-mono px-2 py-1 rounded-md border border-cf-border bg-cf-surface text-cf-muted hover:text-cf-accent hover:border-cf-accent/60 cursor-pointer transition-colors"
                  title="Disable both voiceover and captions in one click for music/silent manhwa edits"
                >
                  Quick: No Voice + No Captions
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={renderingMode !== null || selectedCount === 0}
                  onClick={() => handleRenderPicker(true)}
                >
                  {renderingMode === "preview" ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Play className="w-3.5 h-3.5" />
                  )}
                  Render 540×960 Fast Preview
                </Button>
                <Button
                  size="sm"
                  disabled={renderingMode !== null || selectedCount === 0}
                  onClick={() => handleRenderPicker(false)}
                >
                  {renderingMode === "final" ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Film className="w-3.5 h-3.5" />
                  )}
                  Render Final 1080×1920 MP4
                </Button>
              </div>

              {outUrl && (
                <div className="pt-2 border-t border-cf-border space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-cf-accent font-medium flex items-center gap-1.5">
                      <CheckCircle2 className="w-4 h-4" />
                      {out?.final_mp4 ? "Final 1080×1920 MP4 Ready" : "Preview Ready"}
                    </span>
                    <span className="text-cf-dim tabular-nums">
                      {out?.width}×{out?.height} · {out?.duration}s · {out?.encoder}
                    </span>
                  </div>
                  <TunnelVideo
                    controls
                    playsInline
                    src={outUrl}
                    className="w-full max-h-[260px] rounded-xl bg-black border border-cf-border"
                  />
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    <SmartDownloadButton
                      sourceUrl={outUrl}
                      fileName={`${job.name.replace(/[^a-zA-Z0-9_-]+/g, "_")}_reel.mp4`}
                      studio="studio3"
                      label="Download"
                      title="Save into ClipCat Clips/Studio 3/"
                      className="inline-flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl bg-cf-deep border border-cf-border text-xs font-medium text-cf-text hover:border-cf-accent/50 cursor-pointer disabled:opacity-50"
                    />
                    <Button size="sm" onClick={() => onOpenSendToPhone(outUrl)}>
                      <Smartphone className="w-3.5 h-3.5" />
                      Send to Phone
                    </Button>
                    {onOpenYouTube && (
                      <Button size="sm" variant="secondary" onClick={() => onOpenYouTube(outUrl)}>
                        <Youtube className="w-3.5 h-3.5 text-red-400" />
                        YouTube
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={sharingPack}
                      onClick={async () => {
                        setSharingPack(true);
                        try {
                          const packTitle = job.source_attribution?.title || job.name;
                          const packText = `${packTitle} #Shorts\n\n${
                            out?.post_pack?.post_txt || out?.post_pack?.description || ""
                          }`.trim();
                          if (packText && navigator.clipboard?.writeText) {
                            navigator.clipboard.writeText(packText).catch(() => {});
                          }
                          const blob = await fetchTunnelBlob(outUrl, {
                            cache: "no-store",
                            expectPrefix: "video/",
                          });
                          const outcome = await shareVideoNative({
                            blob,
                            fileName: `${packTitle}.mp4`,
                            title: packTitle,
                            text: packText,
                          });
                          if (outcome === "shared") {
                            toast.success("Shared MP4 & copied post pack to clipboard!");
                          } else if (outcome === "unsupported") {
                            toast.info("Post pack copied! Use YouTube or Send to Phone to post.");
                          }
                        } catch (err) {
                          toast.error(err instanceof Error ? err.message : "Share failed");
                        } finally {
                          setSharingPack(false);
                        }
                      }}
                      title="Copy caption/hashtags and open Share Sheet with the MP4 in one tap"
                    >
                      {sharingPack ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Share2 className="w-3.5 h-3.5 text-cf-accent" />
                      )}
                      Share + Copy
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>
      </div>

      {/* Mobile Floating Mini Preview Bar (appears when scrolled below picker frame) */}
      {showFloatingBar && selectedCount > 0 && (
        <div className="md:hidden fixed inset-x-3 bottom-[calc(4.6rem+env(safe-area-inset-bottom))] z-30 flex items-center justify-between gap-2 px-3 py-2 rounded-2xl bg-cf-panel/95 backdrop-blur-xl border border-cf-accent/45 shadow-2xl text-xs">
          <button
            type="button"
            onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}
            className="inline-flex items-center gap-1.5 text-cf-text font-medium truncate cursor-pointer"
          >
            <ArrowUp className="w-3.5 h-3.5 text-cf-accent shrink-0" />
            <span className="truncate">
              Picker · {selectedCount} cuts ({estimatedDur.toFixed(1)}s)
            </span>
          </button>
          <button
            type="button"
            onClick={() =>
              browserPlaying
                ? stopBrowserPreview()
                : (setPlayIndex(0), setBrowserPlaying(true), window.scrollTo({ top: 0, behavior: "smooth" }))
            }
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-cf-accent text-cf-accent-ink font-bold text-[11px] shrink-0 cursor-pointer"
          >
            {browserPlaying ? <Square className="w-3 h-3" /> : <Play className="w-3 h-3" />}
            {browserPlaying ? "Stop" : "Play"}
          </button>
        </div>
      )}

      {/* Bottom Selected Timeline Strip (Drag-to-reorder, View Large, Remove, Duration sync) */}
      <Card className="p-3.5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-cf-text">
              Selected Timeline Strip ({selectedCount} cuts · {estimatedDur.toFixed(1)}s synced)
            </span>
            {selection && selection.items.length >= 2 && (() => {
              const firstTxt = (selection.items[0]?.narration_text || "").toLowerCase();
              const lastTxt = (selection.items[selection.items.length - 1]?.narration_text || "").toLowerCase();
              if (!firstTxt || !lastTxt) return null;
              const firstWords = new Set(firstTxt.split(/[^a-z0-9\u0900-\u097f]+/).filter((w) => w.length > 3));
              const overlap = lastTxt.split(/[^a-z0-9\u0900-\u097f]+/).some((w) => w.length > 3 && firstWords.has(w));
              const isCliff = /(\.\.\.|…|\?|but then|until|wait|तभी|पर|लेकिन)/i.test(lastTxt);
              return (
                <span
                  title="Checks if your ending loops back cleanly into your opening hook for higher Shorts retention"
                  className={`px-2 py-0.5 rounded-full border text-[10px] font-mono ${
                    overlap || isCliff
                      ? "bg-cf-moss/50 border-cf-accent/40 text-cf-accent"
                      : "bg-cf-panel border-cf-border text-cf-dim"
                  }`}
                >
                  {overlap ? "Loop Match ✓" : isCliff ? "Cliffhanger Hook ✓" : "Loop Tip: Tie ending to hook"}
                </span>
              );
            })()}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {selection && selection.items.length > 0 && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  const fmtTs = (sec: number) => {
                    const ms = Math.max(0, Math.round(sec * 1000));
                    const h = String(Math.floor(ms / 3600000)).padStart(2, "0");
                    const m = String(Math.floor((ms % 3600000) / 60000)).padStart(2, "0");
                    const s = String(Math.floor((ms % 60000) / 1000)).padStart(2, "0");
                    const r = String(ms % 1000).padStart(3, "0");
                    return `${h}:${m}:${s},${r}`;
                  };
                  const srtBlocks: string[] = [];
                  const txtLines: string[] = [];
                  selection.items.forEach((it, idx) => {
                    const text = (it.caption_text || it.narration_text || "").trim();
                    if (!text) return;
                    const st = slots[idx]?.start_s ?? 0;
                    const dur = slots[idx]?.duration_s ?? it.min_duration_s ?? 1.8;
                    srtBlocks.push(`${srtBlocks.length + 1}\n${fmtTs(st)} --> ${fmtTs(st + dur)}\n${text}`);
                    txtLines.push(`[#${idx + 1}] ${text}`);
                  });
                  const safeBase = (job.name || "clipcat_script").replace(/[^a-zA-Z0-9_-]+/g, "_");
                  const downloadText = (name: string, body: string, mime: string) => {
                    const url = URL.createObjectURL(new Blob([body], { type: mime }));
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = name;
                    document.body.appendChild(a);
                    a.click();
                    a.remove();
                    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
                  };
                  downloadText(`${safeBase}.srt`, srtBlocks.join("\n\n") + "\n", "text/plain;charset=utf-8");
                  downloadText(`${safeBase}_script.txt`, txtLines.join("\n") + "\n", "text/plain;charset=utf-8");
                  toast.success("Downloaded .SRT + .TXT script pack!");
                }}
              >
                <Download className="w-3.5 h-3.5" />
                Export SRT/TXT
              </Button>
            )}
            {estimatedDur > 52 && selection && selection.items.length >= 4 && (() => {
              const parts: { label: string; start: number; end: number }[] = [];
              let pStart = 0;
              let acc = 0;
              selection.items.forEach((it, idx) => {
                const d = slots[idx]?.duration_s || it.min_duration_s || 2.0;
                if (acc > 0 && acc + d > 50 && idx > pStart) {
                  parts.push({ label: `Part ${parts.length + 1} (${pStart + 1}–${idx})`, start: pStart, end: idx });
                  pStart = idx;
                  acc = 0;
                }
                acc += d;
              });
              if (pStart < selection.items.length) {
                parts.push({
                  label: `Part ${parts.length + 1} (${pStart + 1}–${selection.items.length})`,
                  start: pStart,
                  end: selection.items.length,
                });
              }
              return parts.length > 1 ? (
                <div className="inline-flex flex-wrap items-center gap-1">
                  <span className="text-[10px] text-cf-dim">Split ~50s:</span>
                  {parts.map((pt) => (
                    <button
                      key={pt.label}
                      type="button"
                      onClick={() => {
                        const sliced = selection.items.slice(pt.start, pt.end);
                        setUndoHistory((prev) => [...prev.slice(-9), selection.items]);
                        persistSelection(sliced);
                        toast.success(`Kept ${pt.label}! Use Undo to restore all cuts.`);
                      }}
                      className="px-2 py-0.5 rounded-md bg-cf-moss/45 border border-cf-accent/35 text-[10px] text-cf-accent hover:bg-cf-accent hover:text-cf-accent-ink cursor-pointer"
                    >
                      {pt.label}
                    </button>
                  ))}
                </div>
              ) : null;
            })()}
            <span className="text-cf-dim hidden sm:inline">Drag thumbnails to reorder</span>
            <Button
              size="sm"
              variant="secondary"
              disabled={selectedCount === 0}
              onClick={() => setSelectedModalIdx(0)}
            >
              <Eye className="w-3.5 h-3.5" />
              View Selected ({selectedCount})
            </Button>
          </div>
        </div>
        {!selection || selection.items.length === 0 ? (
          <div className="py-5 text-center text-xs text-cf-dim border border-dashed border-cf-border rounded-xl">
            No panels picked yet. Scroll the 9:16 frame above and press Enter or &ldquo;Select This Panel&rdquo;.
          </div>
        ) : (
          <div className="flex items-stretch gap-2 overflow-x-auto pb-1">
            {selection.items.map((it, idx) => {
              const isSel = activeItem?.panel_id === it.panel_id;
              const slotDur = slots[idx]?.duration_s || it.min_duration_s;
              return (
                <div
                  key={`${it.panel_id}_${idx}`}
                  draggable
                  onDragStart={() => setDragItemIdx(idx)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={() => {
                    if (dragItemIdx === null || dragItemIdx === idx) return;
                    const arr = [...selection.items];
                    const [moved] = arr.splice(dragItemIdx, 1);
                    arr.splice(idx, 0, moved);
                    setDragItemIdx(null);
                    persistSelection(arr);
                  }}
                  onClick={() => setActiveItemPanelId(it.panel_id)}
                  className={`relative w-24 shrink-0 rounded-xl border p-1.5 cursor-pointer transition ${
                    isSel
                      ? "border-cf-accent bg-cf-moss/40"
                      : "border-cf-border bg-cf-deep hover:border-cf-accent/50"
                  }`}
                >
                  <div className="flex items-center justify-between text-[10px] text-cf-dim mb-1">
                    <span className="inline-flex items-center gap-0.5 font-medium text-cf-text">
                      <GripVertical className="w-3 h-3" />#{idx + 1}
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedModalIdx(idx);
                        }}
                        className="text-cf-dim hover:text-cf-accent"
                        title="View selected panel full size"
                      >
                        <Maximize2 className="w-3 h-3" />
                      </button>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          const next = selection.items.filter((_, k) => k !== idx);
                          persistSelection(next);
                        }}
                        className="text-cf-dim hover:text-cf-error"
                        title="Remove from selection"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  </div>
                  <TunnelImage
                    src={api.getStudio3PanelImageUrl(job.job_id, it.panel_id, "original", 180)}
                    alt={it.panel_id}
                    compact
                    className="w-full h-24 object-cover rounded-lg bg-black border border-cf-border"
                  />
                  <div className="mt-1 flex items-center justify-between text-[10px] text-cf-muted tabular-nums">
                    <span className="truncate">{it.panel_id}</span>
                    <span>{slotDur.toFixed(1)}s</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* Full-Size Selected Panels Lightbox Viewer */}
      {selectedModalIdx !== null && selection && selection.items[selectedModalIdx] && (() => {
        const curItem = selection.items[selectedModalIdx];
        const curPan = panels.find((p) => p.id === curItem.panel_id) || null;
        const curSlot = slots[selectedModalIdx]?.duration_s || curItem.min_duration_s;
        return (
          <div
            className="fixed inset-0 z-50 bg-black/90 backdrop-blur-md flex flex-col p-4 sm:p-6"
            onClick={() => setSelectedModalIdx(null)}
          >
            <div
              className="max-w-5xl w-full mx-auto flex-1 min-h-0 flex flex-col gap-3"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between gap-3 text-xs text-white">
                <div className="flex items-center gap-2">
                  <span className="px-2.5 py-1 rounded-full bg-[#c1fb79] text-[#08130c] font-bold">
                    Selected #{selectedModalIdx + 1} / {selection.items.length}
                  </span>
                  <span className="font-medium text-cf-text">{curItem.panel_id}</span>
                  {curPan && (
                    <span className="text-cf-dim">
                      {curPan.width}×{curPan.height} · {curItem.fit_mode} · {curItem.effect} · {curSlot.toFixed(1)}s
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setActiveItemPanelId(curItem.panel_id);
                      setSelectedModalIdx(null);
                    }}
                  >
                    Edit in Inspector
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      const next = selection.items.filter((_, k) => k !== selectedModalIdx);
                      persistSelection(next);
                      if (next.length === 0) setSelectedModalIdx(null);
                      else if (selectedModalIdx >= next.length) setSelectedModalIdx(next.length - 1);
                    }}
                  >
                    <X className="w-3.5 h-3.5 text-cf-error" />
                    Remove
                  </Button>
                  <button
                    type="button"
                    onClick={() => setSelectedModalIdx(null)}
                    className="p-2 rounded-xl bg-cf-panel border border-cf-border text-cf-text hover:border-cf-accent"
                    title="Close (Esc)"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              <div className="relative flex-1 min-h-0 bg-[#080a0d] border border-cf-border rounded-2xl flex items-center justify-center p-3 overflow-hidden">
                <TunnelImage
                  src={api.getStudio3PanelImageUrl(job.job_id, curItem.panel_id, "original", 1400)}
                  alt={curItem.panel_id}
                  eager
                  retryLabel={`${curItem.panel_id} failed to load`}
                  className="max-h-full max-w-full object-contain rounded-lg"
                />
                {selection.items.length > 1 && (
                  <>
                    <button
                      type="button"
                      disabled={selectedModalIdx <= 0}
                      onClick={() => setSelectedModalIdx((i) => (i !== null && i > 0 ? i - 1 : i))}
                      className="absolute left-3 top-1/2 -translate-y-1/2 p-2.5 rounded-full bg-black/75 border border-white/20 text-white hover:border-cf-accent disabled:opacity-25"
                      title="Previous (←)"
                    >
                      <ChevronLeft className="w-5 h-5" />
                    </button>
                    <button
                      type="button"
                      disabled={selectedModalIdx >= selection.items.length - 1}
                      onClick={() =>
                        setSelectedModalIdx((i) =>
                          i !== null && i < selection.items.length - 1 ? i + 1 : i
                        )
                      }
                      className="absolute right-3 top-1/2 -translate-y-1/2 p-2.5 rounded-full bg-black/75 border border-white/20 text-white hover:border-cf-accent disabled:opacity-25"
                      title="Next (→)"
                    >
                      <ChevronRight className="w-5 h-5" />
                    </button>
                  </>
                )}
              </div>

              {(curItem.narration_text || curPan?.ocr_text) && (
                <div className="p-3 rounded-xl bg-cf-panel border border-cf-border text-xs space-y-1">
                  {curItem.narration_text && (
                    <div>
                      <span className="text-cf-accent font-semibold">Narration: </span>
                      <span className="text-cf-text">{curItem.narration_text}</span>
                    </div>
                  )}
                  {curPan?.ocr_text && (
                    <div className="text-cf-muted">
                      <span className="font-semibold text-cf-dim">OCR: </span>
                      {curPan.ocr_text}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        );
      })()}
    </div>
  );
}
