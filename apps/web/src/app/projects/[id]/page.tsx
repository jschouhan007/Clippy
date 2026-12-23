"use client";

import React, { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import {
  ArrowLeft,
  Sparkles,
  Film,
  Scissors,
  Crop,
  Trophy,
  Download,
  Loader2,
  Play,
  Pause,
  SlidersHorizontal,
  Palette,
  Volume2,
  Globe,
  Archive,
  Users,
  Wand2,
  Copy,
  Check,
  X,
  RefreshCw,
  AlertCircle,
  CheckCircle2,
  Zap,
  BarChart3,
  Crosshair,
  Mic,
  Eye,
  ChevronDown,
  Smartphone,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import { TunnelVideo } from "@/components/ui/TunnelMedia";
import { useProgressEta } from "@/lib/eta";
import {
  CAPTION_STYLE_OPTIONS,
  VISUAL_EFFECT_OPTIONS,
  getCaptionStyleMeta,
  getVisualEffectCss,
} from "@/lib/styles";
import {
  CandidateClip,
  CharacterFocusPlan,
  ContentProfileSpec,
  EditStyle,
  ExportFpsMode,
  ExportQualityLevel,
  ExportResolutionProfile,
  ExportVideoCodec,
  FxPreview,
  MusicTrack,
  Project,
  ProjectBranding,
  RenderJob,
  SceneBoundary,
  SocialMetadata,
  SourceSpeechLanguage,
  StylePreset,
  TimelineCharacterRule,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { ScrollControls } from "@/components/ui/ScrollControls";
import { useStudio } from "@/components/providers/StudioProvider";
import { TimelineBar } from "@/components/studio/TimelineBar";
import { ViralityBreakdown } from "@/components/studio/ViralityBreakdown";
import { LiveCropPreviewModal } from "@/components/studio/LiveCropPreviewModal";
import { TranscriptStudio } from "@/components/studio/TranscriptStudio";
import { ABCompareModal } from "@/components/studio/ABCompareModal";
import { BrandingAudioPanel } from "@/components/studio/BrandingAudioPanel";
import { EffectsMotionStudio } from "@/components/studio/EffectsMotionStudio";
import { ExportBundlePanel } from "@/components/studio/ExportBundlePanel";
import { PresetModal } from "@/components/studio/PresetModal";
import { SendToPhoneModal, SendToPhoneTarget } from "@/components/studio/SendToPhoneModal";
import { YouTubePostModal, YouTubePostTarget } from "@/components/studio/YouTubePostModal";
import { SmartDownloadButton } from "@/components/studio/SmartDownloadButton";

const PLATFORMS = [
  { id: "tiktok", label: "TikTok · 9:16", dims: "1080×1920" },
  { id: "youtube_shorts", label: "YouTube Shorts · 9:16", dims: "1080×1920" },
  { id: "instagram_reels", label: "IG Reels · 9:16", dims: "1080×1920" },
  { id: "instagram_post", label: "Instagram · 1:1", dims: "1080×1080" },
  { id: "linkedin", label: "LinkedIn · 1:1", dims: "1080×1080" },
  { id: "twitter", label: "X / Twitter · 16:9", dims: "1280×720" },
  { id: "youtube", label: "YouTube Wide · 16:9", dims: "1920×1080" },
];

const SOURCE_LANGUAGES: { code: SourceSpeechLanguage; label: string }[] = [
  { code: "auto", label: "Auto Detect (English / Hindi)" },
  { code: "en", label: "English Speech (en)" },
  { code: "hi", label: "Hindi Speech · हिन्दी (hi)" },
];

const LANGUAGES = [
  { code: "", label: "Match Spoken Language (EN / HI)" },
  { code: "en", label: "English (en)" },
  { code: "hi", label: "Hindi · हिन्दी (hi)" },
];

function fmtTime(sec: number) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function ProjectStudioContent() {
  const params = useParams();
  const router = useRouter();
  const projectId = params.id as string;
  const { toast } = useStudio();

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const videoContainerRef = useRef<HTMLDivElement | null>(null);
  const [activeTab, setActiveTab] = useState<"clips" | "effects" | "transcript" | "branding" | "publish">("clips");

  // Core data
  const [project, setProject] = useState<Project | null>(null);
  const [clips, setClips] = useState<CandidateClip[]>([]);
  const [latestJob, setLatestJob] = useState<RenderJob | null>(null);
  const [scenes, setScenes] = useState<SceneBoundary[]>([]);
  const [presets, setPresets] = useState<Record<string, StylePreset>>({});
  const [tracks, setTracks] = useState<MusicTrack[]>([]);
  const [branding, setBranding] = useState<ProjectBranding | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingPct, setLoadingPct] = useState(15);
  const [loadingStage, setLoadingStage] = useState("Connecting to Creator Studio...");

  // Player state
  const [currentTime, setCurrentTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [activeClipId, setActiveClipId] = useState<string | null>(null);
  const [selectedClipIds, setSelectedClipIds] = useState<string[]>([]);
  const [pickFaceMode, setPickFaceMode] = useState(false);
  const [pickingFace, setPickingFace] = useState(false);
  const [activePickCharId, setActivePickCharId] = useState<string | null>(null);
  const [selectedTimelineRuleId, setSelectedTimelineRuleId] = useState<string | null>(null);
  const [videoContentBox, setVideoContentBox] = useState<{
    left: number;
    top: number;
    width: number;
    height: number;
  } | null>(null);
  const [lastClickRipple, setLastClickRipple] = useState<{ xPct: number; yPct: number } | null>(null);

  // Studio Render Config Sidebar
  const [selectedPresetId, setSelectedPresetId] = useState<string>("");
  const [platform, setPlatform] = useState("tiktok");
  const [clipCount, setClipCount] = useState(5);
  const [targetDuration, setTargetDuration] = useState<number>(30);
  const [strictUnder1Min, setStrictUnder1Min] = useState<boolean>(false);
  const [clickbaitHooks, setClickbaitHooks] = useState<boolean>(false);
  const [captionStyle, setCaptionStyle] = useState("bold_hook");
  const [captionFontSize, setCaptionFontSize] = useState<number | null>(null);
  const [visualEffect, setVisualEffect] = useState("none");
  const [editStyle, setEditStyle] = useState<EditStyle>("clean");
  const [profileId, setProfileId] = useState<string>("auto");
  const [profiles, setProfiles] = useState<ContentProfileSpec[]>([]);
  const [burnHook, setBurnHook] = useState(false);
  const [punchIn, setPunchIn] = useState(false);
  const [tightenSilence, setTightenSilence] = useState(true);
  const [speechCleanup, setSpeechCleanup] = useState(false);
  const [splitTwoSpeakers, setSplitTwoSpeakers] = useState(false);
  const [framingMode, setFramingMode] = useState("auto");
  const [musicTrack, setMusicTrack] = useState("");
  const [sourceLanguage, setSourceLanguage] = useState<SourceSpeechLanguage>("auto");
  const [targetLanguage, setTargetLanguage] = useState("");
  const [bilingual, setBilingual] = useState(false);
  const [hookOverrides, setHookOverrides] = useState<Record<string, string>>({});
  const [qualityLevel, setQualityLevel] = useState<ExportQualityLevel>("high");
  const [resolutionProfile, setResolutionProfile] = useState<ExportResolutionProfile>("auto_source");
  const [fpsMode, setFpsMode] = useState<ExportFpsMode>("source");
  const [videoCodec, setVideoCodec] = useState<ExportVideoCodec>("h264");
  const [characterFocus, setCharacterFocus] = useState<CharacterFocusPlan>({
    characters: [],
    selected_character_ids: [],
    timeline_rules: [],
    filter_clips_by_selected: false,
    smoothness_preset: "ultra_steady",
  });

  // Operations
  const [suggesting, setSuggesting] = useState(false);
  const [startingRender, setStartingRender] = useState(false);
  const [phoneTarget, setPhoneTarget] = useState<SendToPhoneTarget | null>(null);
  const [youtubeTarget, setYoutubeTarget] = useState<YouTubePostTarget | null>(null);
  const [fxPreview, setFxPreview] = useState<FxPreview | null>(null);
  const [showFxDetails, setShowFxDetails] = useState(false);
  const [liveGradePreview, setLiveGradePreview] = useState(true);
  const [inspectorOpen, setInspectorOpen] = useState({
    framing: true,
    style: true,
    quality: true,
    audio: true,
  });

  // Modals
  const [cropModalClip, setCropModalClip] = useState<CandidateClip | null>(null);
  const [abModalClip, setAbModalClip] = useState<CandidateClip | null>(null);
  const [showPresetModal, setShowPresetModal] = useState(false);

  // AI Viral Pack modal
  const [aiModalClip, setAiModalClip] = useState<CandidateClip | null>(null);
  const [aiMeta, setAiMeta] = useState<SocialMetadata | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [copiedTitleIdx, setCopiedTitleIdx] = useState<number | null>(null);

  // Cloud Visual Consent (explicit opt-in privacy gate)
  const [visualConsent, setVisualConsent] = useState<import("@/types").ProjectVisualConsentInfo | null>(null);
  const [consentAckChecked, setConsentAckChecked] = useState(false);
  const [savingConsent, setSavingConsent] = useState(false);

  const loadWorkspace = async (silent = false) => {
    if (!silent) {
      setLoading(true);
      setLoadingPct(20);
      setLoadingStage("Loading project metadata...");
    }
    try {
      const proj = await api.getProject(projectId);
      setProject(proj);
      if (!silent) {
        setLoadingPct(50);
        setLoadingStage("Loading highlights, presets & render status...");
        setLoading(false);
      }

      const [clipList, job, presetMap, brand, vConsent] = await Promise.all([
        api.getClips(projectId).catch(() => []),
        api.getLatestJob(projectId).catch(() => null),
        api.getPresets().catch(() => ({})),
        api.getBranding(projectId).catch(() => null),
        api.getProjectVisualConsent(projectId).catch(() => null),
      ]);
      setClips(clipList);
      if (job) setLatestJob(job);
      setPresets(presetMap);
      if (vConsent) {
        setVisualConsent(vConsent);
        setConsentAckChecked(Boolean(vConsent.consent?.approved && vConsent.consent?.acknowledged_disclosure));
      }
      if (brand) {
        setBranding(brand);
        if (!silent) {
          if (brand.music_track) setMusicTrack(brand.music_track);
          if (brand.speech_cleanup) setSpeechCleanup(brand.speech_cleanup);
        }
      }

      if (!silent) {
        setLoadingPct(85);
        setLoadingStage("Indexing scenes & audio kit...");
      }

      // Non-blocking secondary resources so large videos never freeze Studio entry
      if (proj.status === "ready" || proj.status === "completed") {
        api
          .getProjectScenes(projectId)
          .then((sceneRes) => setScenes(sceneRes.scenes || []))
          .catch(() => {});
        api
          .getCharacterFocus(projectId)
          .then((cf) => setCharacterFocus(cf))
          .catch(() => {});
      }
      if (!silent || tracks.length === 0) {
        api
          .getAudioLibrary()
          .then((lib) => setTracks(lib.tracks || []))
          .catch(() => {});
        api
          .getEditingProfiles()
          .then((pList) => setProfiles(pList))
          .catch(() => {});
      }
      if (!silent) setLoadingPct(100);
    } catch (err) {
      if (!silent) {
        toast.error(err instanceof Error ? err.message : "Failed to load project");
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    loadWorkspace();
  }, [projectId]);

  // Poll downloading project smoothly for live percentage updates
  useEffect(() => {
    if (!project || (project.status !== "downloading" && project.status !== "processing")) return;
    const t = setInterval(() => loadWorkspace(true), 1500);
    return () => clearInterval(t);
  }, [project?.id, project?.status]);

  // Poll active render job
  useEffect(() => {
    if (!latestJob || (latestJob.status !== "pending" && latestJob.status !== "running")) return;
    const t = setInterval(async () => {
      try {
        const updated = await api.getJobStatus(latestJob.id);
        setLatestJob(updated);
        if (updated.status === "done") {
          toast.success("All clips rendered & quality-checked!");
          loadWorkspace(true);
        } else if (updated.status === "failed") {
          toast.error(updated.error || "Render job failed");
        }
      } catch {
        // ignore transient poll error
      }
    }, 1500);
    return () => clearInterval(t);
  }, [latestJob, toast]);

  // Keyboard shortcuts for Studio player
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (activeTab !== "clips" || !videoRef.current) return;
      if (e.code === "Space") {
        e.preventDefault();
        if (videoRef.current.paused) {
          videoRef.current.play().catch(() => {});
        } else {
          videoRef.current.pause();
        }
      } else if (e.code === "ArrowLeft") {
        e.preventDefault();
        videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime - 5);
      } else if (e.code === "ArrowRight") {
        e.preventDefault();
        videoRef.current.currentTime = Math.min(videoRef.current.duration || 99999, videoRef.current.currentTime + 5);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeTab]);

  const syncVideoContentBox = () => {
    const vEl = videoRef.current;
    const cEl = videoContainerRef.current;
    if (!vEl || !cEl) return;
    const cRect = cEl.getBoundingClientRect();
    if (cRect.width <= 0 || cRect.height <= 0) return;
    const vw = vEl.videoWidth || cRect.width;
    const vh = vEl.videoHeight || cRect.height;
    const containerAspect = cRect.width / cRect.height;
    const videoAspect = vw / Math.max(1, vh);
    let rw = cRect.width;
    let rh = cRect.height;
    let ox = 0;
    let oy = 0;
    if (videoAspect > containerAspect) {
      rh = cRect.width / videoAspect;
      oy = (cRect.height - rh) / 2;
    } else {
      rw = cRect.height * videoAspect;
      ox = (cRect.width - rw) / 2;
    }
    setVideoContentBox({ left: ox, top: oy, width: rw, height: rh });
  };

  useEffect(() => {
    syncVideoContentBox();
    const onResize = () => syncVideoContentBox();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [pickFaceMode, project?.id]);

  const handleTogglePickFaceMode = () => {
    const next = !pickFaceMode;
    setPickFaceMode(next);
    syncVideoContentBox();
    if (next) {
      pauseMasterVideo();
    } else {
      setLastClickRipple(null);
    }
  };

  const pauseMasterVideo = () => {
    if (videoRef.current && !videoRef.current.paused) {
      videoRef.current.pause();
    }
  };

  const handleVideoFrameClick = async (e: React.MouseEvent<HTMLDivElement>) => {
    if (!pickFaceMode || pickingFace) return;
    pauseMasterVideo();
    const rect = e.currentTarget.getBoundingClientRect();
    const xRatio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
    const yRatio = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height)));
    const t = videoRef.current ? videoRef.current.currentTime : currentTime;

    setLastClickRipple({ xPct: xRatio * 100, yPct: yRatio * 100 });
    setPickingFace(true);
    try {
      const res = await api.pickFaceAtFrame(projectId, {
        t,
        x_ratio: xRatio,
        y_ratio: yRatio,
      });
      setCharacterFocus(res.plan);
      setActivePickCharId(res.picked_character.id);

      // Simplified 2-step workflow: automatically create/assign a timeline range at `t`
      // cleanly into the surrounding empty gap so the user can immediately slide handles to adjust!
      const totalDur = Math.max(1, project?.duration || (videoRef.current?.duration || 60));
      const existingRules = [...(res.plan.timeline_rules || [])].sort((a, b) => a.start - b.start);
      const hitRule = existingRules.find((r) => t >= r.start - 0.1 && t <= r.end + 0.1);
      const hitScene = scenes.find((sc) => t >= sc.start && t <= sc.end);
      let updatedRules: TimelineCharacterRule[] = existingRules;
      let focusRuleId: string | null = hitRule?.id || null;

      if (!hitRule) {
        const prevEnd = existingRules.reduce(
          (acc, r) => (r.end <= t + 0.1 ? Math.max(acc, r.end) : acc),
          0
        );
        const nextStart = existingRules.reduce(
          (acc, r) => (r.start >= t - 0.1 ? Math.min(acc, r.start) : acc),
          totalDur
        );
        let s = Math.max(prevEnd, Math.round(Math.max(0, t - 2) * 10) / 10);
        let e = Math.min(nextStart, Math.round(Math.min(totalDur, t + 13) * 10) / 10);
        if (hitScene && hitScene.end - hitScene.start >= 1.0) {
          s = Math.max(prevEnd, Math.round(hitScene.start * 10) / 10);
          e = Math.min(nextStart, Math.round(hitScene.end * 10) / 10);
        }
        if (e - s >= 0.8) {
          const newRule: TimelineCharacterRule = {
            id: `rule_${Date.now()}`,
            start: s,
            end: e,
            character_id: res.picked_character.id,
            mode: "focus_character",
            stability_mode: "steady_lock",
          };
          focusRuleId = newRule.id;
          updatedRules = [...existingRules, newRule].sort((a, b) => a.start - b.start);
        }
      } else if (hitRule.character_id !== res.picked_character.id) {
        if (t - hitRule.start >= 1.0 && hitRule.end - t >= 1.0) {
          // Split existing rule cleanly at `t` so the new character starts at `t`
          const splitTime = Math.round(t * 10) / 10;
          const newRule: TimelineCharacterRule = {
            id: `rule_${Date.now()}`,
            start: splitTime,
            end: hitRule.end,
            character_id: res.picked_character.id,
            mode: "focus_character",
            stability_mode: "steady_lock",
          };
          focusRuleId = newRule.id;
          updatedRules = existingRules
            .flatMap((r) =>
              r.id === hitRule.id ? [{ ...r, end: splitTime }, newRule] : [r]
            )
            .sort((a, b) => a.start - b.start);
        } else {
          focusRuleId = hitRule.id;
          updatedRules = existingRules.map((r) =>
            r.id === hitRule.id
              ? { ...r, mode: "focus_character", character_id: res.picked_character.id }
              : r
          );
        }
      }

      if (updatedRules !== existingRules) {
        const nextPlan: CharacterFocusPlan = {
          ...res.plan,
          timeline_rules: updatedRules,
        };
        setCharacterFocus(nextPlan);
        const savedPlan = await api.updateCharacterFocus(projectId, nextPlan);
        setCharacterFocus(savedPlan);
      }
      if (focusRuleId) setSelectedTimelineRuleId(focusRuleId);

      toast.success(
        `Assigned "${res.picked_character.name}" on timeline — slide its left/right handles below to adjust duration! (Empty gaps use AI auto-clipping)`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not capture face at click location");
    } finally {
      setPickingFace(false);
    }
  };

  const handleTimelineRulesUpdate = async (nextRules: TimelineCharacterRule[]) => {
    const nextPlan: CharacterFocusPlan = {
      ...characterFocus,
      timeline_rules: nextRules,
    };
    setCharacterFocus(nextPlan);
    try {
      const saved = await api.updateCharacterFocus(projectId, nextPlan);
      setCharacterFocus(saved);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save timeline rules");
    }
  };

  const handleDeleteCharacter = async (charId: string) => {
    pauseMasterVideo();
    try {
      const removedChar = characterFocus.characters.find((c) => c.id === charId);
      const updated = await api.deleteCharacter(projectId, charId);
      setCharacterFocus(updated);
      if (activePickCharId === charId) {
        setActivePickCharId(null);
      }
      if (selectedTimelineRuleId && !updated.timeline_rules.some((r) => r.id === selectedTimelineRuleId)) {
        setSelectedTimelineRuleId(null);
      }
      toast.success(`Removed "${removedChar?.name || charId}"`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete character");
    }
  };

  const seekTo = (t: number, keepPaused = true) => {
    setCurrentTime(t);
    if (videoRef.current) {
      videoRef.current.currentTime = t;
      if (keepPaused || pickFaceMode) {
        videoRef.current.pause();
      }
    }
  };

  const applyPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    const p = presets[presetId];
    if (!p) return;
    setPlatform(p.platform);
    setCaptionStyle(p.burn_captions ? p.caption_style : "none");
    setCaptionFontSize(p.caption_font_size ?? null);
    setVisualEffect(p.visual_effect);
    setEditStyle((p.fx_style as EditStyle) || "clean");
    setPunchIn(Boolean(p.punch_in));
    setTightenSilence(p.tighten_silence);
    if (p.music_path) setMusicTrack(p.music_path);
    toast.info(`Applied style preset "${p.name}"`);
  };

  const handleSuggestClips = async () => {
    setSuggesting(true);
    try {
      const noCaptions = captionStyle === "none";
      const suggested = await api.suggestClips(
        projectId,
        clipCount,
        targetDuration,
        strictUnder1Min,
        clickbaitHooks,
        sourceLanguage,
        noCaptions
      );
      setClips(suggested);
      toast.success(
        noCaptions
          ? `Found ${suggested.length} clips (fast audio-energy mode — Whisper STT skipped)!`
          : clickbaitHooks
            ? `Found ${suggested.length} clips prioritized by high-retention spoken dialogues!`
            : `Found ${suggested.length} top viral highlights!`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to analyze clips");
    } finally {
      setSuggesting(false);
    }
  };

  const handlePreviewFx = async () => {
    try {
      const data = await api.getFxPreview(projectId, {
        style: editStyle,
        clipIds: selectedClipIds.length ? selectedClipIds : undefined,
      });
      setFxPreview(data);
      setShowFxDetails(true);
    } catch {
      toast.error("Generate candidate highlights first to inspect FX timeline");
    }
  };

  const handleAutopilot = async () => {
    setStartingRender(true);
    try {
      const job = await api.startAutopilot(projectId, clipCount, captionStyle, visualEffect, targetDuration, editStyle, {
        platform,
        burn_hook: burnHook,
        punch_in: punchIn,
        music_track: musicTrack || undefined,
        speech_cleanup: speechCleanup,
        tighten_silence: tightenSilence,
        target_language: targetLanguage || undefined,
        source_language: sourceLanguage,
        bilingual,
        split_two_speakers: splitTwoSpeakers || framingMode === "interview_split",
        framing_mode: framingMode,
        preset_id: selectedPresetId || undefined,
        caption_font_size: captionStyle === "none" ? undefined : captionFontSize ?? undefined,
        strict_under_1min: strictUnder1Min,
        clickbait_hooks: clickbaitHooks,
        profile_id: profileId !== "auto" ? profileId : undefined,
        quality_level: qualityLevel,
        resolution_profile: resolutionProfile,
        fps_mode: fpsMode,
        video_codec: videoCodec,
        skip_transcription: captionStyle === "none",
      });
      setLatestJob(job);
      toast.info("Autopilot pipeline launched!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start Autopilot");
    } finally {
      setStartingRender(false);
    }
  };

  const handleBatchRender = async (clipIds?: string[]) => {
    const ids = clipIds || (selectedClipIds.length ? selectedClipIds : clips.map((c) => c.id));
    if (ids.length === 0) {
      toast.error("Suggest or create at least one clip first.");
      return;
    }
    setStartingRender(true);
    try {
      const job = await api.batchRender(projectId, {
        clip_ids: ids,
        platform,
        caption_style: captionStyle === "none" ? "default" : captionStyle,
        visual_effect: visualEffect,
        burn_captions: captionStyle !== "none",
        punch_in: punchIn,
        tighten_silence: tightenSilence,
        target_duration: targetDuration,
        style: editStyle,
        burn_hook: burnHook,
        hook_texts: burnHook && Object.keys(hookOverrides).length ? hookOverrides : undefined,
        music_track: musicTrack || undefined,
        speech_cleanup: speechCleanup,
        target_language: targetLanguage || undefined,
        source_language: sourceLanguage,
        bilingual,
        split_two_speakers: splitTwoSpeakers || framingMode === "interview_split",
        framing_mode: framingMode,
        preset_id: selectedPresetId || undefined,
        caption_font_size: captionStyle === "none" ? undefined : captionFontSize ?? undefined,
        strict_under_1min: strictUnder1Min,
        clickbait_hooks: clickbaitHooks,
        profile_id: profileId !== "auto" ? profileId : undefined,
        quality_level: qualityLevel,
        resolution_profile: resolutionProfile,
        fps_mode: fpsMode,
        video_codec: videoCodec,
        skip_transcription: captionStyle === "none",
      });
      setLatestJob(job);
      toast.info(`Rendering ${ids.length} clip(s) for ${platform}...`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Batch render failed");
    } finally {
      setStartingRender(false);
    }
  };

  const handleCancelJob = async () => {
    if (!latestJob) return;
    try {
      const cancelled = await api.cancelJob(latestJob.id);
      setLatestJob(cancelled);
      toast.info("Render job cancelled");
    } catch {
      toast.error("Could not cancel job");
    }
  };

  const handleRetryJob = async () => {
    if (!latestJob) return;
    try {
      const retried = await api.retryJob(latestJob.id);
      setLatestJob(retried);
      toast.info("Retrying render job...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Retry failed");
    }
  };

  const handleOpenAiPack = async (clip: CandidateClip) => {
    setAiModalClip(clip);
    setAiMeta(null);
    setAiLoading(true);
    try {
      const meta = await api.getClipMetadata(projectId, clip.id);
      setAiMeta(meta);
    } catch {
      toast.error("Failed to generate AI viral metadata");
    } finally {
      setAiLoading(false);
    }
  };

  const handleQuickLogAnalytics = async (clipId: string) => {
    try {
      await api.logAnalytics({
        project_id: projectId,
        clip_id: clipId,
        platform,
        caption_style: captionStyle,
        visual_effect: visualEffect,
        style_preset: selectedPresetId || editStyle,
        is_winner: true,
        views: 1000,
        likes: 100,
        completion_rate: 0.75,
        notes: "Logged from Studio Gallery",
      });
      toast.success("Logged to Performance & Ranking Engine!");
    } catch {
      toast.error("Failed to log performance");
    }
  };

  const toggleSelectClip = (id: string) => {
    setSelectedClipIds((prev) => (prev.includes(id) ? prev.filter((c) => c !== id) : [...prev, id]));
  };

  const isImporting = Boolean(
    project && (project.status === "downloading" || project.status === "processing")
  );
  const isJobActive = Boolean(
    latestJob && (latestJob.status === "pending" || latestJob.status === "running")
  );
  const importEta = useProgressEta(
    project ? `import:${project.id}` : null,
    isImporting,
    project?.progress,
    project?.created_at
  );
  const jobEta = useProgressEta(
    latestJob ? `job:${latestJob.id}` : null,
    isJobActive,
    latestJob?.progress,
    latestJob?.created_at
  );

  if (loading && !project) {
    return (
      <div className="min-h-[70vh] flex items-center justify-center p-4">
        <Card className="w-full max-w-md p-6 space-y-3 border-cf-border bg-cf-panel">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 text-sm font-semibold text-cf-text">
              <Loader2 className="w-4 h-4 animate-spin text-cf-accent shrink-0" />
              <span>Opening Creator Studio</span>
            </div>
            <span className="text-xs font-mono tabular-nums font-bold text-cf-accent">
              {loadingPct}%
            </span>
          </div>
          <Progress value={loadingPct} max={100} />
          <p className="text-xs text-cf-muted">{loadingStage}</p>
        </Card>
      </div>
    );
  }

  if (!project) {
    return (
      <div className="max-w-3xl mx-auto py-16 text-center space-y-4">
        <h2 className="text-xl font-bold tracking-tight text-cf-text">Project Not Found</h2>
        <Link href="/studio">
          <Button>Back to Studio</Button>
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6 pb-20 cf-animate-enter">
      {/* Studio Top Bar */}
      <div className="relative overflow-hidden rounded-3xl border border-cf-border/90 bg-gradient-to-br from-cf-panel via-cf-panel to-cf-moss/40 p-5 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.65)]">
        <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-xs font-mono tabular-nums text-cf-dim">
              <Link
                href="/studio"
                className="hover:text-cf-accent inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-cf-deep border border-cf-border transition-colors font-sans font-medium text-cf-muted"
              >
                <ArrowLeft className="w-3 h-3" /> Studio
              </Link>
              <span>/</span>
              <span>{project.id.slice(0, 8)}</span>
              {project.width && project.height && (
                <span className="cf-badge-mono text-[10px] bg-cf-deep border-cf-border text-cf-muted">
                  {project.width}×{project.height}
                </span>
              )}
              {project.duration && (
                <span className="cf-badge-mono text-[10px] bg-cf-deep border-cf-border text-cf-accent">
                  {fmtTime(project.duration)}
                </span>
              )}
            </div>
            <h1 className="text-xl sm:text-2xl font-bold tracking-[-0.03em] text-cf-text truncate">
              {project.name}
            </h1>
          </div>

          {/* Studio Navigation Tabs + Creator Studio 2 Link */}
          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <Link
              href={`/projects/${project.id}/studio-2`}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-cf-moss border border-cf-accent/45 text-cf-accent hover:bg-cf-accent hover:text-cf-accent-ink text-xs font-semibold transition-all shadow-sm"
              title="Open this video in Creator Studio No. 2 (AI High-Retention Narrator + Voices + Jumpy Captions)"
            >
              <Mic className="w-3.5 h-3.5" />
              Creator Studio 2
            </Link>

            <div className="flex flex-wrap items-center gap-1 p-1 rounded-full bg-cf-deep/90 border border-cf-border shrink-0">
              {[
                { id: "clips", label: "Clips & Studio", icon: Film },
                { id: "effects", label: "Effects & Keyframes", icon: Zap },
                { id: "transcript", label: "Transcript Editor", icon: Scissors },
                { id: "branding", label: "Branding & Audio", icon: Palette },
                { id: "publish", label: "Export & Files", icon: Archive },
              ].map((tab) => {
                const Icon = tab.icon;
                const active = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id as typeof activeTab)}
                    className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-xs font-medium border transition-all ${
                      active
                        ? "bg-cf-raised text-cf-accent border-cf-accent/40 font-semibold shadow-sm"
                        : "border-transparent text-cf-muted hover:text-cf-text hover:bg-cf-raised/50"
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {tab.label}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {/* Importing Banner */}
      {isImporting && (
        <Card className="p-4 sm:p-5 border-cf-accent/35 bg-cf-moss/75 space-y-2.5">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3 min-w-0">
              <Loader2 className="w-5 h-5 animate-spin text-cf-accent shrink-0" />
              <div className="min-w-0">
                <div className="text-sm font-semibold text-cf-text truncate">
                  {project.stage_message || "Importing & Preparing Studio Media..."}
                </div>
                <div className="text-xs text-cf-muted">
                  Status: <span className="font-mono text-cf-accent">{project.status}</span>. Highlights &amp; Transcript Editor unlock automatically when ready.
                </div>
              </div>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              {importEta.etaText && (
                <div className="text-right hidden sm:block">
                  <div className="text-xs font-mono font-semibold text-cf-accent">{importEta.etaText}</div>
                  <div className="text-[11px] font-mono text-cf-muted">{importEta.elapsedText}</div>
                </div>
              )}
              <span className="text-sm font-mono tabular-nums font-bold text-cf-accent shrink-0">
                {Math.round((project.progress || 0) * 100)}%
              </span>
            </div>
          </div>
          <Progress value={(project.progress || 0) * 100} max={100} />
          {importEta.etaText && (
            <div className="sm:hidden flex items-center justify-between text-[11px] font-mono text-cf-muted">
              <span className="text-cf-accent font-medium">{importEta.etaText}</span>
              <span>{importEta.elapsedText}</span>
            </div>
          )}
        </Card>
      )}

      {(project.status === "failed" || project.status === "error") && (
        <Card className="p-4 sm:p-5 border-cf-error/45 bg-cf-error/10 flex items-center gap-3 text-cf-error text-sm">
          <AlertCircle className="w-5 h-5 shrink-0" />
          <span>
            {project.error
              ? `Video import failed: ${project.error}`
              : "Video import failed. Check URL accessibility or try uploading a local file instead."}
          </span>
        </Card>
      )}

      {/* TAB 1: CLIPS & STUDIO (Kept mounted across tab switches so Transcript seek plays cleanly) */}
      <div className={activeTab === "clips" ? "grid grid-cols-1 xl:grid-cols-12 gap-6 items-start" : "hidden"}>
        {/* Left Main Workspace */}
        <div id="s1-player" className="xl:col-span-8 space-y-6 scroll-mt-20">
          {/* Proxy Video Player + Timeline Scrubber */}
          {(project.status === "ready" || project.status === "completed") && (
              <Card className="overflow-hidden p-4 space-y-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span className="text-[11px] font-mono font-semibold uppercase tracking-wider text-cf-muted">
                      Master Preview Player
                    </span>
                    <span className="text-[11px] font-mono text-cf-dim hidden sm:inline">
                      Shortcuts: Space (Play) · ←/→ (±5s)
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {visualEffect !== "none" && (
                      <button
                        type="button"
                        onClick={() => setLiveGradePreview((v) => !v)}
                        title="Toggle live CSS visual grade preview on master player"
                        className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-[11px] font-mono border transition-all ${
                          liveGradePreview
                            ? "bg-cf-moss border-cf-accent/45 text-cf-accent font-semibold"
                            : "bg-cf-deep border-cf-border text-cf-muted hover:text-cf-text"
                        }`}
                      >
                        <Eye className="w-3 h-3" />
                        Grade: {VISUAL_EFFECT_OPTIONS.find((v) => v.id === visualEffect)?.label || visualEffect}
                      </button>
                    )}
                    <Button
                      size="sm"
                      variant={pickFaceMode ? "primary" : "secondary"}
                      onClick={handleTogglePickFaceMode}
                      title="Pause & click any person on the video to lock them into Character Timelines below"
                    >
                      <Crosshair className="w-3.5 h-3.5" />
                      {pickFaceMode ? "Done Picking Faces" : "Pick Face on Video"}
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        if (!videoRef.current) return;
                        if (videoRef.current.paused) {
                          if (pickFaceMode) setPickFaceMode(false);
                          videoRef.current.play().catch(() => {});
                        } else {
                          videoRef.current.pause();
                        }
                      }}
                    >
                      {isPlaying ? (
                        <Pause className="w-3.5 h-3.5" />
                      ) : (
                        <Play className="w-3.5 h-3.5" />
                      )}
                      {isPlaying ? "Pause" : "Play"}
                    </Button>
                  </div>
                </div>

                {pickFaceMode && (
                  <div className="rounded-md bg-cf-moss/65 border border-cf-accent/45 px-3 py-1.5 text-xs text-cf-text flex flex-wrap items-center justify-between gap-2">
                    <span>
                      <strong className="text-cf-accent">Manual Face Pick Mode (AI auto-detector off):</strong>{" "}
                      Click directly on a person&apos;s face on the paused video, then adjust their range on{" "}
                      <strong>Character Timelines</strong> below. Click <strong>Done Picking Faces</strong> when finished — empty scenes will be clipped by AI automatically.
                    </span>
                    {pickingFace && (
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] text-cf-accent">
                        <Loader2 className="w-3 h-3 animate-spin" /> Capturing face...
                      </span>
                    )}
                  </div>
                )}

                <div
                  ref={videoContainerRef}
                  className="relative bg-black rounded-2xl overflow-hidden border border-cf-border aspect-video max-h-[390px] flex items-center justify-center shadow-inner"
                >
                  <TunnelVideo
                    ref={videoRef}
                    src={api.getProxyUrl(project.id)}
                    controls={!pickFaceMode}
                    playsInline
                    onLoadedMetadata={syncVideoContentBox}
                    onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                    onPlay={() => setIsPlaying(true)}
                    onPause={() => setIsPlaying(false)}
                    style={
                      liveGradePreview && visualEffect !== "none"
                        ? { filter: getVisualEffectCss(visualEffect), transition: "filter 180ms ease" }
                        : undefined
                    }
                    className="w-full h-full object-contain"
                  />

                  {pickFaceMode && videoContentBox && (
                    <div
                      onClick={handleVideoFrameClick}
                      style={{
                        left: `${videoContentBox.left}px`,
                        top: `${videoContentBox.top}px`,
                        width: `${videoContentBox.width}px`,
                        height: `${videoContentBox.height}px`,
                      }}
                      className="absolute z-20 cursor-crosshair"
                      title="Click any face in this video frame to select/add as a Character"
                    >
                      {lastClickRipple && (
                        <div
                          style={{
                            left: `${lastClickRipple.xPct}%`,
                            top: `${lastClickRipple.yPct}%`,
                          }}
                          className="absolute -translate-x-1/2 -translate-y-1/2 w-14 h-14 rounded-lg border-2 border-cf-accent bg-cf-accent/20 pointer-events-none shadow-[0_0_0_1px_rgba(0,0,0,0.65)]"
                        />
                      )}
                    </div>
                  )}
                </div>

                <TimelineBar
                  projectId={project.id}
                  duration={project.duration || 1}
                  currentTime={currentTime}
                  clips={clips}
                  scenes={scenes}
                  activeClipId={activeClipId}
                  focusPlan={characterFocus}
                  activeCharId={activePickCharId}
                  selectedRuleId={selectedTimelineRuleId}
                  pickFaceMode={pickFaceMode}
                  onSelectChar={(cid) => {
                    pauseMasterVideo();
                    setActivePickCharId(cid);
                  }}
                  onDeleteChar={handleDeleteCharacter}
                  onSelectRuleId={(rid) => {
                    pauseMasterVideo();
                    setSelectedTimelineRuleId(rid);
                  }}
                  onTogglePickMode={handleTogglePickFaceMode}
                  onUpdateRules={(nextRules) => {
                    pauseMasterVideo();
                    handleTimelineRulesUpdate(nextRules);
                  }}
                  onSeek={seekTo}
                  onSelectClip={(c) => {
                    setActiveClipId(c.id);
                    seekTo(c.start, true);
                  }}
                />
              </Card>
            )}

            {/* Active / Latest Render Job Progress Card */}
            {latestJob &&
              (latestJob.status !== "done" || (latestJob.output_paths?.length || 0) === 0) && (
                <Card className="p-4 sm:p-5 space-y-3 border-cf-accent/35 bg-cf-moss/60">
                  <div className="flex items-center justify-between gap-4">
                    <div className="flex items-center gap-2.5 text-sm font-semibold text-cf-text min-w-0">
                      {isJobActive ? (
                        <Loader2 className="w-4 h-4 animate-spin text-cf-accent shrink-0" />
                      ) : latestJob.status === "failed" ? (
                        <AlertCircle className="w-4 h-4 text-cf-error shrink-0" />
                      ) : (
                        <CheckCircle2 className="w-4 h-4 text-cf-dim shrink-0" />
                      )}
                      <span className="truncate">
                        {latestJob.stage_message || `Job Status: ${latestJob.status}`}
                      </span>
                    </div>

                    <div className="flex items-center gap-2.5 shrink-0">
                      {isJobActive && jobEta.etaText && (
                        <span className="text-xs font-mono tabular-nums text-cf-text bg-cf-deep/80 border border-cf-border px-2 py-0.5 rounded-md">
                          {jobEta.etaText}
                        </span>
                      )}
                      <span className="text-xs font-mono tabular-nums font-semibold text-cf-accent">
                        {Math.round((latestJob.progress || 0) * 100)}%
                      </span>
                      {isJobActive && (
                        <Button size="sm" variant="danger" onClick={handleCancelJob}>
                          Cancel
                        </Button>
                      )}
                      {(latestJob.status === "failed" || latestJob.status === "cancelled") && (
                        <Button size="sm" variant="secondary" onClick={handleRetryJob}>
                          <RefreshCw className="w-3.5 h-3.5" /> Retry
                        </Button>
                      )}
                    </div>
                  </div>
                  <Progress value={(latestJob.progress || 0) * 100} max={100} />
                  {isJobActive && (jobEta.elapsedText || jobEta.etaText) && (
                    <div className="flex items-center justify-between text-[11px] font-mono text-cf-muted">
                      <span>{jobEta.elapsedText}</span>
                      <span className="text-cf-accent">{jobEta.etaText}</span>
                    </div>
                  )}
                  {latestJob.error && (
                    <div className="text-xs font-mono text-cf-error">{latestJob.error}</div>
                  )}
                </Card>
              )}

            {/* Rendered Clips Gallery */}
            {latestJob?.status === "done" && (latestJob.output_paths?.length || 0) > 0 && (
              <Card className="p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-cf-border">
                  <div>
                    <h2 className="text-base font-bold tracking-tight text-cf-text flex items-center gap-2">
                      <CheckCircle2 className="w-5 h-5 text-cf-accent" />
                      Rendered Exports ({latestJob.output_paths.length})
                    </h2>
                    <div className="text-xs font-mono text-cf-muted flex flex-wrap items-center gap-2 mt-1">
                      {latestJob.manifest?.platform && (
                        <span>Platform: {latestJob.manifest.platform}</span>
                      )}
                      {latestJob.manifest?.width && latestJob.manifest?.height && (
                        <span className="cf-badge-mono bg-cf-deep border-cf-border text-cf-text">
                          {latestJob.manifest.width}x{latestJob.manifest.height}
                          {latestJob.manifest.fps ? ` · ${latestJob.manifest.fps}fps` : ""}
                        </span>
                      )}
                      {latestJob.manifest?.quality_level && (
                        <span className="cf-badge-mono bg-cf-deep border-cf-border text-cf-accent uppercase">
                          {latestJob.manifest.quality_level} · {(latestJob.manifest.video_codec || "h264").toUpperCase()}
                        </span>
                      )}
                      {latestJob.manifest?.source_hdr_tonemapped && (
                        <span className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted">
                          HDR→SDR BT.709
                        </span>
                      )}
                      {latestJob.manifest?.encoder && (
                        <span className="cf-badge-mono bg-cf-deep border-cf-border text-cf-text">
                          <Zap className="w-3 h-3 text-cf-accent" />
                          {latestJob.manifest.encoder}
                        </span>
                      )}
                    </div>
                  </div>

                  <a
                    href={api.getExportZipUrl(latestJob.id)}
                    download={`clipcat_export_${latestJob.id.slice(0, 8)}.zip`}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs font-semibold transition-colors"
                  >
                    <Archive className="w-3.5 h-3.5" />
                    Export ZIP Bundle
                  </a>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                  {latestJob.output_paths.map((_, idx) => {
                    const meta =
                      latestJob.manifest?.clips?.[idx] ||
                      latestJob.manifest?.variants?.[idx];
                    const jobPlat = latestJob.manifest?.platform || platform;
                    const aspectClass = ["youtube", "twitter", "landscape"].includes(jobPlat)
                      ? "aspect-video"
                      : ["instagram_post", "linkedin", "square"].includes(jobPlat)
                      ? "aspect-square"
                      : "aspect-[9/16]";
                    return (
                      <div
                        key={idx}
                        className="rounded-xl border border-cf-border bg-cf-deep overflow-hidden flex flex-col"
                      >
                        <div className={`bg-black ${aspectClass} max-h-[300px] flex items-center justify-center border-b border-cf-border`}>
                          <TunnelVideo
                            src={api.getDownloadUrl(latestJob.id, idx)}
                            controls
                            playsInline
                            className="w-full h-full object-contain"
                          />
                        </div>

                        <div className="p-3 space-y-2.5 flex-1 flex flex-col justify-between">
                          <div className="space-y-1.5">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-xs font-semibold font-mono text-cf-text truncate">
                                {meta?.label || meta?.clip_id || `Clip #${idx + 1}`}
                              </span>
                              {meta?.qa_passed !== false ? (
                                <span className="cf-badge-mono bg-cf-moss border-cf-accent/30 text-cf-accent shrink-0">
                                  QA Passed
                                </span>
                              ) : (
                                <span className="cf-badge-mono bg-cf-warn/15 border-cf-warn/35 text-cf-warn shrink-0">
                                  QA Warning
                                </span>
                              )}
                            </div>

                            {meta?.tracking_mode && (
                              <div
                                title={meta.fallback_reason || undefined}
                                className="cf-badge-mono bg-cf-panel border-cf-border text-cf-muted"
                              >
                                Track: {meta.tracking_mode.replace("_", " ")}
                              </div>
                            )}

                            {meta?.qa_details?.video_bitrate_kbps && (
                              <div className="text-[10px] font-mono text-cf-dim">
                                {meta.qa_details.video_bitrate_kbps} kbps
                                {meta.qa_details.pix_fmt ? ` · ${meta.qa_details.pix_fmt}` : ""}
                              </div>
                            )}

                            {meta?.fallback_reason && (
                              <p className="text-[11px] text-cf-warn leading-snug">
                                Note: {meta.fallback_reason}
                              </p>
                            )}
                          </div>

                          <div className="flex flex-wrap items-center gap-2 pt-1">
                            <SmartDownloadButton
                              sourceUrl={api.getDownloadUrl(latestJob.id, idx)}
                              fileName={`clip_${idx + 1}.mp4`}
                              studio="studio1"
                              label="Download"
                              title="Save into ClipCat Clips/Studio 1/"
                              className="flex-1 min-w-[96px] inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-raised hover:bg-cf-accent hover:text-cf-accent-ink border border-cf-border text-xs font-semibold text-cf-text transition-colors cursor-pointer disabled:opacity-50"
                            />
                            <button
                              type="button"
                              onClick={() => {
                                const matchedClip = clips.find((c) => c.id === meta?.clip_id) || clips[idx];
                                setPhoneTarget({
                                  jobId: latestJob.id,
                                  clipIndex: idx,
                                  title: meta?.label || matchedClip?.hook_caption || meta?.clip_id || `Clip #${idx + 1}`,
                                  defaultCaption:
                                    meta?.hook_text ||
                                    matchedClip?.hook_caption ||
                                    matchedClip?.text?.slice(0, 220) ||
                                    "",
                                });
                              }}
                              className="inline-flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-xs font-semibold text-cf-accent hover:border-cf-accent/55 transition-colors"
                              title="Send byte-identical MP4 directly to your Android PWA"
                            >
                              <Smartphone className="w-3.5 h-3.5" /> Phone
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                const matchedClip = clips.find((c) => c.id === meta?.clip_id) || clips[idx];
                                setYoutubeTarget({
                                  jobId: latestJob.id,
                                  clipIndex: idx,
                                  title: meta?.label || matchedClip?.hook_caption || meta?.clip_id || `Clip #${idx + 1}`,
                                  defaultCaption:
                                    meta?.hook_text ||
                                    matchedClip?.hook_caption ||
                                    matchedClip?.text?.slice(0, 220) ||
                                    "",
                                  sourceStudio: "Studio 1",
                                });
                              }}
                              className="inline-flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-xs font-semibold text-red-400 hover:border-red-500/55 transition-colors"
                              title="Publish MP4 directly to YouTube"
                            >
                              <Youtube className="w-3.5 h-3.5" /> YouTube
                            </button>
                            <button
                              type="button"
                              onClick={() => handleQuickLogAnalytics(meta?.clip_id || `clip_${idx}`)}
                              className="p-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-muted hover:text-cf-accent hover:border-cf-accent/40 transition-colors"
                              title="Log as performing winner in Analytics"
                              aria-label="Log to Analytics"
                            >
                              <BarChart3 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Card>
            )}

            {/* Candidate Highlights */}
            <div id="s1-clips" className="space-y-4 scroll-mt-20">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-bold tracking-[-0.02em] text-cf-text">
                    AI Viral Highlight Candidates ({clips.length})
                  </h2>
                  <p className="text-xs text-cf-muted mt-0.5">
                    Click any thumbnail to jump in the timeline, inspect live speaker framing, or launch A/B style variants.
                  </p>
                </div>

                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={handleSuggestClips}
                    disabled={suggesting || isImporting}
                  >
                    {suggesting ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />
                    ) : (
                      <Sparkles className="w-3.5 h-3.5 text-cf-accent" />
                    )}
                    {clips.length > 0 ? "Re-Suggest Viral Clips" : "Suggest Viral Clips"}
                  </Button>
                </div>
              </div>

              {clips.length === 0 ? (
                <Card className="p-10 text-center border-dashed border-cf-border bg-cf-panel/70 space-y-3">
                  <Sparkles className="w-8 h-8 text-cf-accent mx-auto" />
                  <div className="text-sm font-semibold text-cf-text">
                    No highlight candidates generated yet
                  </div>
                  <p className="text-xs text-cf-muted max-w-md mx-auto">
                    Click &ldquo;Suggest Viral Clips&rdquo; to transcribe &amp; rank top hooks, or run Full AI Autopilot from the right studio panel.
                  </p>
                </Card>
              ) : (
                <div className="space-y-3.5">
                  {clips.map((clip, index) => {
                    const score = Math.round(
                      (clip.scores?.final ??
                        clip.scores?.combined ??
                        clip.scores?.rule ??
                        clip.scores?.hook ??
                        0.8) * 100
                    );
                    const checked = selectedClipIds.includes(clip.id);
                    return (
                      <Card
                        key={clip.id}
                        className={`p-4 sm:p-5 transition-all duration-150 ${
                          activeClipId === clip.id
                            ? "border-cf-accent/65 bg-cf-moss/45 ring-1 ring-cf-accent/35 shadow-md"
                            : "hover:border-cf-accent/35"
                        }`}
                      >
                        <div className="flex flex-col sm:flex-row gap-4">
                          {/* Thumbnail */}
                          <div className="relative w-full sm:w-44 aspect-video sm:aspect-[4/3] rounded-2xl overflow-hidden bg-cf-deep border border-cf-border shrink-0 group">
                            <img
                              src={api.getClipThumbnailUrl(projectId, clip.id)}
                              alt={`Clip ${clip.id}`}
                              onError={(e) => {
                                (e.currentTarget as HTMLImageElement).style.display = "none";
                              }}
                              className="w-full h-full object-cover"
                            />
                            <button
                              type="button"
                              onClick={() => {
                                setActiveClipId(clip.id);
                                seekTo(clip.start);
                              }}
                              className="absolute inset-0 bg-black/45 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center text-cf-accent"
                              title="Play in master player"
                              aria-label={`Play clip ${clip.id}`}
                            >
                              <Play className="w-7 h-7 fill-current" />
                            </button>
                            <div className="absolute bottom-1.5 right-1.5 px-1.5 py-0.5 rounded bg-cf-bg/90 border border-cf-border text-cf-text text-[10px] font-mono tabular-nums">
                              {fmtTime(clip.duration)}
                            </div>
                          </div>

                          {/* Details */}
                          <div className="flex-1 min-w-0 space-y-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2 min-w-0">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => toggleSelectClip(clip.id)}
                                  className="cf-checkbox"
                                  title="Select for batch export"
                                />
                                <span className="text-xs font-semibold font-mono text-cf-text">
                                  #{index + 1} · {clip.id}
                                </span>
                                <span className="text-[11px] font-mono tabular-nums text-cf-dim">
                                  {fmtTime(clip.start)} → {fmtTime(clip.end)}
                                </span>
                              </div>

                              <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent font-semibold">
                                Viral Score {score}%
                              </span>
                            </div>

                            {(clip.hook_caption || (clip.retention_highlights && clip.retention_highlights.length > 0)) && (
                              <div className="px-2.5 py-2 rounded-lg bg-cf-moss/55 border border-cf-accent/30 space-y-1">
                                {clip.hook_caption && (
                                  <div className="flex items-center justify-between gap-2">
                                    <span className="text-[10px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
                                      Hook Caption · {clip.hook_caption}
                                    </span>
                                    {!burnHook && (
                                      <button
                                        type="button"
                                        onClick={() => {
                                          setHookOverrides((prev) => ({
                                            ...prev,
                                            [clip.id]: clip.hook_caption || "",
                                          }));
                                          setBurnHook(true);
                                          toast.success("Enabled hook banner using transcribed dialogue hook");
                                        }}
                                        className="text-[10px] font-medium text-cf-accent hover:underline shrink-0"
                                      >
                                        Burn as Hook
                                      </button>
                                    )}
                                  </div>
                                )}
                                {clip.retention_highlights && clip.retention_highlights.length > 0 && (
                                  <p className="text-[11px] text-cf-muted leading-snug line-clamp-2">
                                    {clip.retention_highlights[0]}
                                  </p>
                                )}
                              </div>
                            )}

                            <p
                              onClick={() => {
                                setActiveClipId(clip.id);
                                seekTo(clip.start);
                              }}
                              className="text-xs sm:text-sm text-cf-text leading-relaxed line-clamp-3 cursor-pointer hover:text-cf-accent transition-colors"
                            >
                              &ldquo;{clip.text}&rdquo;
                            </p>

                            {clip.rationale && (
                              <p className="text-[11px] text-cf-muted italic">{clip.rationale}</p>
                            )}

                            <ViralityBreakdown scores={clip.scores || {}} />

                            {burnHook && (
                              <div className="pt-1">
                                <input
                                  type="text"
                                  placeholder={
                                    clip.hook_caption
                                      ? `Auto hook: ${clip.hook_caption} (type to override)`
                                      : "Optional hook banner override (leave empty to auto-extract)"
                                  }
                                  value={hookOverrides[clip.id] || ""}
                                  onChange={(e) =>
                                    setHookOverrides((prev) => ({
                                      ...prev,
                                      [clip.id]: e.target.value,
                                    }))
                                  }
                                  className="cf-input py-1.5 text-[11px]"
                                />
                              </div>
                            )}

                            <div className="flex flex-wrap items-center gap-2 pt-1">
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => {
                                  setActiveClipId(clip.id);
                                  setActiveTab("effects");
                                }}
                              >
                                <Zap className="w-3.5 h-3.5 text-cf-accent" />
                                Effects &amp; FX
                              </Button>

                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => setCropModalClip(clip)}
                              >
                                <Crop className="w-3.5 h-3.5 text-cf-accent" />
                                Live Crop
                              </Button>

                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => setAbModalClip(clip)}
                              >
                                <Trophy className="w-3.5 h-3.5 text-cf-accent" />
                                A/B Variants
                              </Button>

                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => handleOpenAiPack(clip)}
                              >
                                <Wand2 className="w-3.5 h-3.5 text-cf-accent" />
                                AI Viral Pack
                              </Button>

                              <Button
                                size="sm"
                                onClick={() => handleBatchRender([clip.id])}
                                disabled={startingRender || isJobActive}
                                className="ml-auto"
                              >
                                <Film className="w-3.5 h-3.5" />
                                Render Clip
                              </Button>
                            </div>
                          </div>
                        </div>
                      </Card>
                    );
                  })}

                  <Card className="p-4 cf-step-footer mt-0">
                    <div className="text-xs text-cf-muted">
                      Step 2: Configure Captions, Color Grade, Language &amp; Audio in the Studio Controls panel before rendering.
                    </div>
                    <button
                      type="button"
                      onClick={() => document.getElementById("s1-export")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                      className="cf-cta-next"
                    >
                      Next: Configure Captions &amp; Effects →
                    </button>
                  </Card>
                </div>
              )}
            </div>
          </div>

          {/* Right Sticky Export Sidebar (Organized collapsible sections, independently scrollable) */}
          <div
            id="s1-export"
            className="xl:col-span-4 xl:sticky xl:top-20 xl:max-h-[calc(100vh-5.5rem)] xl:overflow-y-auto xl:pr-1.5 space-y-4 scroll-mt-20"
          >
            <Card className="p-5 space-y-4">
              <div className="flex items-center justify-between pb-3.5 border-b border-cf-border/80">
                <h3 className="text-sm font-bold tracking-tight text-cf-text flex items-center gap-2">
                  <span className="p-1.5 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent">
                    <SlidersHorizontal className="w-3.5 h-3.5" />
                  </span>
                  Export Studio Controls
                </h3>
                <button
                  type="button"
                  onClick={() => setShowPresetModal(true)}
                  className="px-3 py-1 rounded-full bg-cf-deep border border-cf-border text-[11px] font-medium text-cf-accent hover:border-cf-accent/50 transition-colors"
                >
                  Save / Import Preset
                </button>
              </div>

              {/* Section 1: Preset, Platform & Framing */}
              <div className="rounded-2xl border border-cf-border/80 bg-cf-deep/55 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setInspectorOpen((s) => ({ ...s, framing: !s.framing }))}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs font-semibold text-cf-text hover:bg-cf-raised/40 transition-colors"
                >
                  <span className="flex items-center gap-2">
                    <Crop className="w-3.5 h-3.5 text-cf-accent" />
                    1 · Platform, Framing &amp; Clips
                  </span>
                  <ChevronDown
                    className={`w-3.5 h-3.5 text-cf-muted transition-transform duration-200 ${
                      inspectorOpen.framing ? "rotate-180" : ""
                    }`}
                  />
                </button>
                <div className={inspectorOpen.framing ? "px-3.5 pb-3.5 pt-1 space-y-3" : "hidden"}>
              {/* Reusable Style Preset */}
              <div>
                <label className="cf-label">Style Preset</label>
                <select
                  value={selectedPresetId}
                  onChange={(e) => applyPreset(e.target.value)}
                  className="cf-select text-xs"
                >
                  <option value="">Custom Studio Settings</option>
                  {Object.values(presets).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.platform.replace("_", " ")})
                    </option>
                  ))}
                </select>
              </div>

              {/* Target Platform */}
              <div>
                <label className="cf-label">Target Platform &amp; Aspect Ratio</label>
                <select
                  value={platform}
                  onChange={(e) => {
                    setPlatform(e.target.value);
                    setSelectedPresetId("");
                  }}
                  className="cf-select text-xs"
                >
                  {PLATFORMS.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label} ({p.dims})
                    </option>
                  ))}
                </select>
              </div>

              {/* Framing / Crop Style Choice */}
              <div>
                <label className="cf-label">Clip Framing &amp; Crop Layout</label>
                <select
                  value={framingMode}
                  onChange={(e) => {
                    const next = e.target.value;
                    setFramingMode(next);
                    if (next === "interview_split") setSplitTwoSpeakers(true);
                    else if (next === "cropped" || next === "blurred_fit" || next === "center") setSplitTwoSpeakers(false);
                  }}
                  className="cf-select text-xs"
                >
                  <option value="auto">Auto Smart (Crop + Blurred Fit Fallback)</option>
                  <option value="cropped">Vertical Crop Only (Reels / Shorts Full-Bleed)</option>
                  <option value="blurred_fit">Full Frame + Blurred Background</option>
                  <option value="interview_split">Two-Speaker Split Screen</option>
                  <option value="center">Static Center Crop</option>
                </select>
                <p className="mt-1 text-[11px] leading-snug text-cf-dim">
                  Choose <span className="text-cf-muted font-medium">Vertical Crop Only</span> for edge-to-edge Reels/Shorts crops, or <span className="text-cf-muted font-medium">Auto Smart</span> / <span className="text-cf-muted font-medium">Blurred</span> for wide uncropped shots.
                </p>
                {(characterFocus.characters.length > 0 || characterFocus.timeline_rules.length > 0) && (
                  <div className="mt-2 px-2.5 py-1.5 rounded-md bg-cf-moss/50 border border-cf-accent/35 text-[11px] text-cf-text flex items-center justify-between gap-2">
                    <span className="truncate">
                      Focus Active:{" "}
                      <strong className="text-cf-accent">
                        {characterFocus.selected_character_ids.length} selected
                      </strong>
                      {characterFocus.timeline_rules.length > 0
                        ? ` · ${characterFocus.timeline_rules.length} timeline rule${
                            characterFocus.timeline_rules.length > 1 ? "s" : ""
                          }`
                        : ""}
                    </span>
                    <span className="font-mono text-[10px] text-cf-muted shrink-0">
                      {characterFocus.smoothness_preset}
                    </span>
                  </div>
                )}
              </div>

              {/* Clips & Duration */}
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="cf-label">Clips Count</label>
                    <input
                      type="number"
                      min={1}
                      max={15}
                      value={clipCount}
                      onChange={(e) =>
                        setClipCount(Math.max(1, parseInt(e.target.value, 10) || 1))
                      }
                      className="cf-input text-xs font-mono tabular-nums"
                    />
                  </div>
                  <div>
                    <label className="cf-label">Target Length</label>
                    <select
                      value={targetDuration}
                      onChange={(e) => {
                        const val = parseInt(e.target.value, 10);
                        setTargetDuration(val);
                        if (val > 60 && strictUnder1Min) {
                          setStrictUnder1Min(false);
                        }
                      }}
                      className="cf-select text-xs"
                    >
                      <optgroup label="Short &amp; Snappy (≤ 1 min)">
                        <option value={15}>15s · Ultra Short</option>
                        <option value={30}>30s · Viral Reel</option>
                        <option value={45}>45s · Story Arc</option>
                        <option value={60}>60s · 1 Minute</option>
                      </optgroup>
                      <optgroup label="Extended Clips (1 – 3 min Max)">
                        <option value={75}>1m 15s · 1.25 min (75s)</option>
                        <option value={90}>1m 30s · 1.5 min (90s)</option>
                        <option value={105}>1m 45s · 1.75 min (105s)</option>
                        <option value={120}>2 min · Deep Story (120s)</option>
                        <option value={150}>2m 30s · 2.5 min (150s)</option>
                        <option value={180}>3 min · Max Length (180s)</option>
                      </optgroup>
                    </select>
                  </div>
                </div>

                <label className="flex items-center justify-between gap-2.5 px-3 py-2 rounded-lg border border-cf-border bg-cf-deep/70 hover:border-cf-accent/35 cursor-pointer transition-colors">
                  <span className="flex items-center gap-2 text-xs text-cf-text">
                    <input
                      type="checkbox"
                      checked={strictUnder1Min}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setStrictUnder1Min(checked);
                        if (checked && targetDuration > 60) {
                          setTargetDuration(45);
                        }
                      }}
                      className="rounded border-cf-border bg-cf-panel text-cf-accent focus:ring-cf-accent/50"
                    />
                    <span>
                      <span className="font-medium">Strictly under 1 min</span>
                      <span className="block text-[10px] font-mono text-cf-dim">
                        Hard-cap every clip &lt; 60.0s (Shorts / Reels safe)
                      </span>
                    </span>
                  </span>
                  {strictUnder1Min && (
                    <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/30 shrink-0">
                      &lt; 60s
                    </span>
                  )}
                </label>

                <label
                  className="flex items-center justify-between gap-2.5 px-3 py-2 rounded-lg border border-cf-border bg-cf-deep/70 hover:border-cf-accent/35 cursor-pointer transition-colors"
                  title="Analyzes transcribed speech captions for retention-grabbing dialogues, anchors clips around those spoken hooks, and distills clickbait hook captions"
                >
                  <span className="flex items-center gap-2 text-xs text-cf-text">
                    <input
                      type="checkbox"
                      checked={clickbaitHooks}
                      onChange={(e) => setClickbaitHooks(e.target.checked)}
                      className="rounded border-cf-border bg-cf-panel text-cf-accent focus:ring-cf-accent/50"
                    />
                    <span>
                      <span className="font-medium">Clickbait Retention Dialogues</span>
                      <span className="block text-[10px] font-mono text-cf-dim">
                        Find high-retention spoken dialogues &amp; transcribe hook captions
                      </span>
                    </span>
                  </span>
                  {clickbaitHooks && (
                    <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/30 shrink-0">
                      Hooks AI
                    </span>
                  )}
                </label>
              </div>
                </div>
              </div>

              {/* Section 2: Captions & Visual Color Grade */}
              <div className="rounded-2xl border border-cf-border/80 bg-cf-deep/55 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setInspectorOpen((s) => ({ ...s, style: !s.style }))}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs font-semibold text-cf-text hover:bg-cf-raised/40 transition-colors"
                >
                  <span className="flex items-center gap-2">
                    <Palette className="w-3.5 h-3.5 text-cf-accent" />
                    2 · Captions &amp; Color Grading
                  </span>
                  <ChevronDown
                    className={`w-3.5 h-3.5 text-cf-muted transition-transform duration-200 ${
                      inspectorOpen.style ? "rotate-180" : ""
                    }`}
                  />
                </button>
                <div className={inspectorOpen.style ? "px-3.5 pb-3.5 pt-1 space-y-3" : "hidden"}>
              {/* Captions & Filter FX */}
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="cf-label">Caption Theme</label>
                    <select
                      value={captionStyle}
                      onChange={(e) => {
                        setCaptionStyle(e.target.value);
                        setSelectedPresetId("");
                      }}
                      className="cf-select text-xs"
                    >
                      {(["Trending Pop", "Box & Neon", "Classic", "Minimal"] as const).map(
                        (grp) => (
                          <optgroup key={grp} label={grp}>
                            {CAPTION_STYLE_OPTIONS.filter((s) => s.group === grp).map(
                              (s) => (
                                <option key={s.id} value={s.id}>
                                  {s.label}
                                </option>
                              )
                            )}
                          </optgroup>
                        )
                      )}
                      <option value="none">No Captions (Fast · Skip STT)</option>
                    </select>
                    {captionStyle === "none" && (
                      <p className="text-[10px] text-cf-accent mt-1 font-mono">
                        Fast mode: Whisper speech-to-text &amp; caption burn skipped.
                      </p>
                    )}
                  </div>
                  <div>
                    <label className="cf-label flex items-center justify-between">
                      <span>Visual Grade FX</span>
                      <span
                        className="w-2.5 h-2.5 rounded-full border border-white/30"
                        style={{
                          backgroundColor:
                            VISUAL_EFFECT_OPTIONS.find((v) => v.id === visualEffect)?.swatch || "#94A3B8",
                        }}
                      />
                    </label>
                    <select
                      value={visualEffect}
                      onChange={(e) => {
                        setVisualEffect(e.target.value);
                        setSelectedPresetId("");
                      }}
                      className="cf-select text-xs"
                    >
                      {(["Trending", "Standard"] as const).map((grp) => (
                        <optgroup key={grp} label={`${grp} Grades`}>
                          {VISUAL_EFFECT_OPTIONS.filter((v) => v.group === grp).map(
                            (v) => (
                              <option key={v.id} value={v.id}>
                                {v.label}
                              </option>
                            )
                          )}
                        </optgroup>
                      ))}
                    </select>
                  </div>
                </div>

                {(() => {
                  const previewMeta = getCaptionStyleMeta(captionStyle);
                  if (!previewMeta) return null;
                  const words = previewMeta.sample.split(" ");
                  const hiIdx = Math.min(1, Math.max(0, words.length - 1));
                  const effectiveSize = captionFontSize ?? previewMeta.defaultFontSize;
                  const previewFontPx = Math.max(10, Math.min(28, Math.round(effectiveSize * 0.31)));
                  const quickSizes: { label: string; value: number | null }[] = [
                    { label: "Auto", value: null },
                    { label: "S 38", value: 38 },
                    { label: "M 48", value: 48 },
                    { label: "L 58", value: 58 },
                    { label: "XL 70", value: 70 },
                  ];
                  return (
                    <div className="p-3 rounded-lg bg-cf-bg/90 border border-cf-border space-y-2.5">
                      <div className="flex items-center justify-between gap-2 text-[10px] font-mono uppercase tracking-wider text-cf-dim">
                        <span>Live Subtitle Preview</span>
                        <span className="text-cf-accent tabular-nums">
                          {captionFontSize ? `Custom · ${effectiveSize}px` : `Auto · ${effectiveSize}px`}
                        </span>
                      </div>

                      <div className="min-h-[60px] px-2.5 py-3 rounded-md bg-gradient-to-b from-neutral-900 to-black border border-cf-border/60 flex items-center justify-center overflow-hidden">
                        <div
                          className={`px-2.5 py-1 rounded text-center font-extrabold tracking-tight leading-tight transition-all duration-150 ${
                            previewMeta.italic ? "italic" : ""
                          } ${previewMeta.mono ? "font-mono" : ""} ${
                            previewMeta.serif ? "font-serif font-semibold" : ""
                          }`}
                          style={{
                            fontSize: `${previewFontPx}px`,
                            backgroundColor: previewMeta.boxBg || "transparent",
                            color: previewMeta.primaryHex,
                            textShadow: previewMeta.glowHex
                              ? `0 0 8px ${previewMeta.glowHex}, 0 1px 2px #000`
                              : "0 1px 2px rgba(0,0,0,0.95)",
                          }}
                        >
                          {words.map((w, i) => (
                            <span
                              key={i}
                              className="inline-block mx-0.5"
                              style={
                                i === hiIdx
                                  ? {
                                      color: previewMeta.accentHex,
                                      transform: "scale(1.08)",
                                    }
                                  : undefined
                              }
                            >
                              {previewMeta.uppercase ? w.toUpperCase() : w}
                            </span>
                          ))}
                        </div>
                      </div>

                      <div className="space-y-1.5 pt-1 border-t border-cf-border/50">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="font-medium text-cf-muted">Subtitle Size</span>
                          <span className="font-mono tabular-nums text-cf-text">
                            {effectiveSize}px <span className="text-cf-dim">(28–84px)</span>
                          </span>
                        </div>
                        <input
                          type="range"
                          min={28}
                          max={84}
                          step={2}
                          value={effectiveSize}
                          onChange={(e) => {
                            setCaptionFontSize(parseInt(e.target.value, 10));
                            setSelectedPresetId("");
                          }}
                          aria-label="Subtitle Font Size"
                          className="w-full accent-cf-accent cursor-pointer h-1.5 bg-cf-raised rounded-lg"
                        />
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {quickSizes.map((preset) => {
                            const active =
                              preset.value === null
                                ? captionFontSize === null
                                : captionFontSize === preset.value;
                            return (
                              <button
                                key={preset.label}
                                type="button"
                                onClick={() => {
                                  setCaptionFontSize(preset.value);
                                  setSelectedPresetId("");
                                }}
                                className={`px-2 py-0.5 rounded text-[10px] font-mono border transition-colors ${
                                  active
                                    ? "bg-cf-raised text-cf-accent border-cf-accent/45 font-semibold"
                                    : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text"
                                }`}
                              >
                                {preset.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    </div>
                  );
                })()}
              </div>

              {/* AI FX Energy & Preview */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="cf-label mb-0">Dynamic FX Energy</label>
                  <button
                    type="button"
                    onClick={handlePreviewFx}
                    className="text-[11px] font-medium text-cf-accent hover:underline"
                  >
                    Inspect FX Cues
                  </button>
                </div>
                <select
                  value={editStyle}
                  onChange={(e) => {
                    setEditStyle(e.target.value as EditStyle);
                    setSelectedPresetId("");
                  }}
                  className="cf-select text-xs"
                >
                  <option value="clean">Clean (Subtle cuts &amp; safe framing)</option>
                  <option value="punchy">Punchy (Dynamic punch-ins &amp; SFX)</option>
                  <option value="cinematic">Cinematic (Letterbox &amp; warm grade)</option>
                  <option value="chaotic">Chaotic (High-retention edits)</option>
                </select>

                <div className="mt-2">
                  <label className="cf-label">Content Profile (AI Editing Brain)</label>
                  <select
                    value={profileId}
                    onChange={(e) => setProfileId(e.target.value)}
                    className="cf-select text-xs"
                  >
                    <option value="auto">Auto-Detect Content Type (Recommended)</option>
                    {profiles.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>

                {showFxDetails && fxPreview && (
                  <div className="mt-2 p-2.5 rounded-lg bg-cf-deep border border-cf-border text-[11px] space-y-1.5">
                    <div className="flex justify-between font-semibold text-cf-text">
                      <span>FX Schedule Preview ({fxPreview.style})</span>
                      <button
                        type="button"
                        onClick={() => setShowFxDetails(false)}
                        className="text-cf-dim hover:text-cf-text"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                    <div className="font-mono text-cf-muted">
                      {fxPreview.clips.length} scenes · Seed {fxPreview.seed}
                    </div>
                    <div className="max-h-28 overflow-y-auto space-y-1 pt-1 border-t border-cf-border/50">
                      {fxPreview.clips.map((sc) => (
                        <div key={sc.scene_id} className="text-[10px] font-mono text-cf-dim">
                          <span className="text-cf-accent">{sc.clip_id}</span>: {sc.cues.length} cues ({(sc.cue_kinds || []).join(", ") || "clean"})
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* Export Quality & HD Fidelity Controls */}
              <div className="rounded-xl border border-cf-border bg-cf-deep/70 p-3 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-cf-muted">
                    Export Quality &amp; Resolution
                  </span>
                  <span className="text-[10px] font-mono text-cf-accent">
                    BT.709 · Lanczos
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-1.5">
                  {([
                    { id: "standard", label: "Standard" },
                    { id: "high", label: "High (Rec)" },
                    { id: "maximum", label: "Maximum" },
                  ] as const).map((tier) => (
                    <button
                      key={tier.id}
                      type="button"
                      onClick={() => setQualityLevel(tier.id)}
                      className={`px-2 py-1.5 rounded-lg text-[11px] font-semibold border transition-colors ${
                        qualityLevel === tier.id
                          ? "bg-cf-accent text-cf-accent-ink border-cf-accent"
                          : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text"
                      }`}
                    >
                      {tier.label}
                    </button>
                  ))}
                </div>
                <p className="text-[10px] text-cf-dim leading-snug">
                  {qualityLevel === "standard" && "Balanced GPU speed & clean clarity (QP 20, 192 kbps audio)."}
                  {qualityLevel === "high" && "Sharp detail preservation via GPU encoder (QP 17, 256 kbps audio)."}
                  {qualityLevel === "maximum" && "Maximum fidelity GPU master export (QP 15, 320 kbps audio)."}
                </p>

                <div>
                  <label className="cf-label">Output Resolution</label>
                  <select
                    value={resolutionProfile}
                    onChange={(e) => setResolutionProfile(e.target.value as ExportResolutionProfile)}
                    className="cf-select text-xs"
                  >
                    <option value="auto_source">Auto · Match Source (Prevent Upscaling)</option>
                    <option value="source">Native Source (Keep Original Pixels)</option>
                    <option value="720p">720p HD</option>
                    <option value="1080p">1080p Full HD</option>
                    <option value="1440p">1440p QHD</option>
                    <option value="4k">4K UHD (Up to 2160p)</option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="cf-label">Frame Rate</label>
                    <select
                      value={fpsMode}
                      onChange={(e) => setFpsMode(e.target.value as ExportFpsMode)}
                      className="cf-select text-xs"
                    >
                      <option value="source">Preserve Source FPS</option>
                      <option value="24">24 fps Cinema</option>
                      <option value="30">30 fps Standard</option>
                      <option value="60">60 fps Smooth</option>
                    </select>
                  </div>
                  <div>
                    <label className="cf-label">Video Codec</label>
                    <select
                      value={videoCodec}
                      onChange={(e) => setVideoCodec(e.target.value as ExportVideoCodec)}
                      className="cf-select text-xs"
                    >
                      <option value="h264">H.264 (Universal)</option>
                      <option value="h265">H.265 / HEVC</option>
                    </select>
                  </div>
                </div>
              </div>
                </div>
              </div>

              {/* Section 3: Audio, Language & Automation Toggles */}
              <div className="rounded-2xl border border-cf-border/80 bg-cf-deep/55 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setInspectorOpen((s) => ({ ...s, audio: !s.audio }))}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between text-xs font-semibold text-cf-text hover:bg-cf-raised/40 transition-colors"
                >
                  <span className="flex items-center gap-2">
                    <Volume2 className="w-3.5 h-3.5 text-cf-accent" />
                    3 · Language, Music &amp; Smart Toggles
                  </span>
                  <ChevronDown
                    className={`w-3.5 h-3.5 text-cf-muted transition-transform duration-200 ${
                      inspectorOpen.audio ? "rotate-180" : ""
                    }`}
                  />
                </button>
                <div className={inspectorOpen.audio ? "px-3.5 pb-3.5 pt-1 space-y-3" : "hidden"}>
              {/* Translation & Music Quick Selectors */}
              <div className="grid grid-cols-1 gap-3">
                <div>
                  <label className="cf-label flex items-center gap-1.5">
                    <Mic className="w-3.5 h-3.5 text-cf-accent" />
                    Spoken Video Audio Language (STT)
                  </label>
                  <select
                    value={sourceLanguage}
                    onChange={(e) => setSourceLanguage(e.target.value as SourceSpeechLanguage)}
                    className="cf-select text-xs"
                  >
                    {SOURCE_LANGUAGES.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="cf-label flex items-center gap-1.5">
                    <Globe className="w-3.5 h-3.5 text-cf-accent" />
                    Output Caption Language (EN ↔ HI)
                  </label>
                  <select
                    value={targetLanguage}
                    onChange={(e) => setTargetLanguage(e.target.value)}
                    className="cf-select text-xs"
                  >
                    {LANGUAGES.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.label}
                      </option>
                    ))}
                  </select>
                  {targetLanguage && (
                    <label className="flex items-center gap-2 text-xs text-cf-muted mt-2 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={bilingual}
                        onChange={(e) => setBilingual(e.target.checked)}
                        className="cf-checkbox"
                      />
                      Bilingual Dual Captions (Original + Translated)
                    </label>
                  )}
                </div>

                <div>
                  <label className="cf-label flex items-center gap-1.5">
                    <Volume2 className="w-3.5 h-3.5 text-cf-accent" />
                    Background Music Bed
                  </label>
                  <select
                    value={musicTrack}
                    onChange={(e) => {
                      setMusicTrack(e.target.value);
                      setSelectedPresetId("");
                    }}
                    className="cf-select text-xs"
                  >
                    <option value="">None (or Project Branding Default)</option>
                    {musicTrack && !tracks.some((t) => t.id === musicTrack) && (
                      <option value={musicTrack}>Custom Branding Track</option>
                    )}
                    {tracks.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} ({t.bpm} BPM)
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Pro Toggles */}
              <div className="p-3 rounded-lg bg-cf-deep border border-cf-border space-y-2.5 text-xs">
                <label className="flex items-center justify-between gap-2 text-cf-text cursor-pointer" title="Burns transcribed clickbait dialogue hook captions (or your custom text per clip) across the opening seconds">
                  <span>Burn Opening Hook Text</span>
                  <input
                    type="checkbox"
                    checked={burnHook}
                    onChange={(e) => setBurnHook(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>

                <label className="flex items-center justify-between gap-2 text-cf-text cursor-pointer">
                  <span>Opening Punch-In Camera Zoom</span>
                  <input
                    type="checkbox"
                    checked={punchIn}
                    onChange={(e) => {
                      setPunchIn(e.target.checked);
                      setSelectedPresetId("");
                    }}
                    className="cf-checkbox"
                  />
                </label>

                <label className="flex items-center justify-between gap-2 text-cf-text cursor-pointer">
                  <span className="flex items-center gap-1.5">
                    <Users className="w-3.5 h-3.5 text-cf-accent" />
                    Two-Speaker Split Screen Framing
                  </span>
                  <input
                    type="checkbox"
                    checked={splitTwoSpeakers || framingMode === "interview_split"}
                    onChange={(e) => {
                      const checked = e.target.checked;
                      setSplitTwoSpeakers(checked);
                      if (checked && framingMode !== "auto" && framingMode !== "interview_split") {
                        setFramingMode("interview_split");
                      } else if (!checked && framingMode === "interview_split") {
                        setFramingMode("auto");
                      }
                    }}
                    className="cf-checkbox"
                  />
                </label>

                <label
                  className="flex items-center justify-between gap-2 text-cf-text cursor-pointer"
                  title="Lets dialogue breathe for 2s before trimming excess dead air"
                >
                  <span>Tighten Dead Silence Pauses (2s+ Gaps)</span>
                  <input
                    type="checkbox"
                    checked={tightenSilence}
                    onChange={(e) => {
                      setTightenSilence(e.target.checked);
                      setSelectedPresetId("");
                    }}
                    className="cf-checkbox"
                  />
                </label>

                <label className="flex items-center justify-between gap-2 text-cf-text cursor-pointer">
                  <span>Speech Noise Denoiser + Loudnorm</span>
                  <input
                    type="checkbox"
                    checked={speechCleanup}
                    onChange={(e) => setSpeechCleanup(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
              </div>
                </div>
              </div>

              {/* CTA Buttons */}
              <div className="space-y-2.5 pt-1">
                <Button
                  size="lg"
                  onClick={handleAutopilot}
                  disabled={startingRender || isJobActive || isImporting}
                  className="w-full"
                >
                  {startingRender || isJobActive ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <Sparkles className="w-4 h-4" />
                  )}
                  Run One-Click AI Autopilot
                </Button>

                {clips.length > 0 && (
                  <Button
                    variant="secondary"
                    onClick={() => handleBatchRender()}
                    disabled={startingRender || isJobActive}
                    className="w-full"
                  >
                    <Film className="w-4 h-4" />
                    Render{" "}
                    {selectedClipIds.length > 0
                      ? `Selected (${selectedClipIds.length})`
                      : `All (${clips.length}) Clips`}
                  </Button>
                )}

                {isJobActive && (
                  <Button
                    variant="danger"
                    onClick={handleCancelJob}
                    className="w-full"
                  >
                    Cancel Active Render ({Math.round((latestJob?.progress || 0) * 100)}%)
                  </Button>
                )}
              </div>
            </Card>

            {/* Cloud Visual Analysis Privacy & Consent Card */}
            {visualConsent && (
              <Card className="p-4 space-y-3 border-cf-border bg-cf-panel/90">
                <div className="flex items-center justify-between gap-2 pb-2 border-b border-cf-border">
                  <span className="text-xs font-semibold text-cf-text">
                    Cloud Visual Privacy Control
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded font-mono text-[10px] border ${
                      visualConsent.consent.valid_for_current_source && visualConsent.global_visual_enabled
                        ? "text-cf-accent border-cf-accent/40 bg-cf-moss/40"
                        : "text-cf-muted border-cf-border bg-cf-deep"
                    }`}
                  >
                    {visualConsent.local_only
                      ? "Local-Only Mode"
                      : visualConsent.consent.valid_for_current_source
                      ? "Consented"
                      : "Local-Only (Default)"}
                  </span>
                </div>
                <p className="text-[11px] text-cf-muted leading-relaxed">
                  {visualConsent.disclosure}
                </p>
                <div className="text-[10px] font-mono text-cf-dim">
                  Target Model: {visualConsent.model}
                </div>
                <label className="flex items-start gap-2 text-[11px] text-cf-text cursor-pointer">
                  <input
                    type="checkbox"
                    checked={consentAckChecked}
                    onChange={(e) => setConsentAckChecked(e.target.checked)}
                    className="cf-checkbox mt-0.5 shrink-0"
                  />
                  <span>
                    I confirm this footage contains no personal faces, voices, or confidential material and acknowledge OpenRouter/NVIDIA free-endpoint logging.
                  </span>
                </label>
                <div className="flex items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={savingConsent || !consentAckChecked || visualConsent.local_only}
                    onClick={async () => {
                      setSavingConsent(true);
                      try {
                        const updated = await api.updateProjectVisualConsent(projectId, {
                          approved: true,
                          acknowledged_disclosure: consentAckChecked,
                        });
                        setVisualConsent(updated);
                        toast.success("Cloud visual consent saved for this media hash.");
                      } catch (err) {
                        toast.error(err instanceof Error ? err.message : "Failed to save consent");
                      } finally {
                        setSavingConsent(false);
                      }
                    }}
                    className="flex-1"
                  >
                    Approve Cloud Visuals
                  </Button>
                  {visualConsent.consent.approved && (
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={savingConsent}
                      onClick={async () => {
                        setSavingConsent(true);
                        try {
                          const updated = await api.updateProjectVisualConsent(projectId, {
                            approved: false,
                            acknowledged_disclosure: false,
                          });
                          setVisualConsent(updated);
                          setConsentAckChecked(false);
                          toast.info("Cloud visual consent revoked.");
                        } finally {
                          setSavingConsent(false);
                        }
                      }}
                    >
                      Revoke
                    </Button>
                  )}
                </div>
                {visualConsent.visual_analysis_status && (
                  <div className="p-2 rounded bg-cf-deep border border-cf-border text-[10px] font-mono text-cf-muted space-y-0.5">
                    <div>
                      Stage: <strong className="text-cf-text">{visualConsent.visual_analysis_status.status}</strong>
                      {typeof visualConsent.visual_analysis_status.frames_sent === "number" &&
                        ` · Sent ${visualConsent.visual_analysis_status.frames_sent} non-face frames` +
                        (visualConsent.visual_analysis_status.batches_total
                          ? ` (${visualConsent.visual_analysis_status.batches_completed || 0}/${visualConsent.visual_analysis_status.batches_total} batches)`
                          : "") +
                        ` (${visualConsent.visual_analysis_status.frames_skipped_privacy || 0} skipped)`}
                    </div>
                    {visualConsent.visual_analysis_status.skip_reason && (
                      <div className="text-cf-dim">{visualConsent.visual_analysis_status.skip_reason}</div>
                    )}
                  </div>
                )}
              </Card>
            )}
          </div>
      </div>

      {/* TAB: EFFECTS & KEYFRAME MOTION STUDIO */}
      {activeTab === "effects" && (
        <EffectsMotionStudio
          projectId={projectId}
          clips={clips}
          activeClipId={activeClipId}
          onSelectClip={(cid) => setActiveClipId(cid)}
          platform={platform}
          captionStyle={captionStyle}
          captionFontSize={captionFontSize}
          onProfileApplied={(pid) => setProfileId(pid)}
          onRenderClip={(cid) => {
            setActiveTab("clips");
            handleBatchRender([cid]);
          }}
        />
      )}

      {/* TAB 2: TRANSCRIPT STUDIO (Kept mounted so search/selections/diarization persist) */}
      <div className={activeTab === "transcript" ? "block" : "hidden"}>
        <TranscriptStudio
          projectId={projectId}
          currentTime={currentTime}
          onSeek={(t) => {
            setCurrentTime(t);
            if (videoRef.current) {
              videoRef.current.currentTime = t;
              videoRef.current.play().catch(() => {});
            }
          }}
          onClipCreated={() => {
            loadWorkspace(true);
            setActiveTab("clips");
          }}
          selectedClipId={activeClipId}
        />
      </div>

      {/* TAB 3: BRANDING & AUDIO */}
      {activeTab === "branding" && (
        <BrandingAudioPanel
          projectId={projectId}
          onBrandingSaved={(b) => {
            setBranding(b);
            setMusicTrack(b.music_track || "");
            setSpeechCleanup(b.speech_cleanup);
          }}
        />
      )}

      {/* TAB 4: OFFLINE EXPORT & BUNDLE */}
      {activeTab === "publish" && (
        <ExportBundlePanel latestJob={latestJob} clips={clips} />
      )}

      {/* MODALS */}
      {cropModalClip && (
        <LiveCropPreviewModal
          projectId={projectId}
          clipId={cropModalClip.id}
          clipStart={cropModalClip.start}
          clipEnd={cropModalClip.end}
          platform={platform}
          initialFramingMode={framingMode}
          characterFocus={characterFocus}
          onFramingModeChange={(next) => {
            setFramingMode(next);
            if (next === "interview_split") setSplitTwoSpeakers(true);
            else if (["cropped", "blurred_fit", "center"].includes(next)) setSplitTwoSpeakers(false);
          }}
          onClose={() => setCropModalClip(null)}
        />
      )}

      {abModalClip && (
        <ABCompareModal
          projectId={projectId}
          clip={abModalClip}
          platform={platform}
          onClose={() => setAbModalClip(null)}
          onWinnerPicked={(v) => {
            if (v.caption_style) setCaptionStyle(v.caption_style);
            if (v.visual_effect) setVisualEffect(v.visual_effect);
            if (v.style) setEditStyle(v.style as EditStyle);
          }}
        />
      )}

      {showPresetModal && (
        <PresetModal
          currentConfig={{
            caption_style: captionStyle === "none" ? "default" : captionStyle,
            visual_effect: visualEffect,
            platform,
            fx_style: editStyle,
            burn_captions: captionStyle !== "none",
            punch_in: punchIn,
            tighten_silence: tightenSilence,
            pad_colour: "black",
            music_path: musicTrack || null,
            caption_font_size: captionFontSize,
          }}
          onClose={() => setShowPresetModal(false)}
          onSaved={(created) => {
            setPresets((prev) => ({ ...prev, [created.id]: created }));
            setSelectedPresetId(created.id);
          }}
        />
      )}

      {/* AI Viral Pack & Nemotron Modal */}
      {aiModalClip && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4">
          <div className="cf-animate-enter bg-cf-panel border border-cf-border rounded-2xl max-w-2xl w-full max-h-[88vh] flex flex-col overflow-hidden shadow-2xl">
            <div className="px-5 py-3.5 border-b border-cf-border bg-cf-deep/75 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Wand2 className="w-4 h-4 text-cf-accent" />
                <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                  Offline Copy Pack ·{" "}
                  <span className="font-mono text-cf-muted">{aiModalClip.id}</span>
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setAiModalClip(null)}
                className="p-1 rounded-md text-cf-dim hover:text-cf-text hover:bg-cf-raised transition-colors"
                aria-label="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-5 text-xs">
              {aiLoading ? (
                <div className="py-10 flex items-center justify-center gap-2 text-cf-muted">
                  <Loader2 className="w-4 h-4 animate-spin text-cf-accent" /> Generating hooks, titles &amp; hashtags...
                </div>
              ) : aiMeta ? (
                <div className="space-y-4">
                  <div className="p-3.5 rounded-lg bg-cf-moss border border-cf-accent/35">
                    <div className="text-[11px] font-mono uppercase tracking-wider font-semibold text-cf-accent mb-1.5">
                      Suggested Burned Hook Text
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-sm font-semibold text-cf-text">
                        {aiMeta.hook_overlay}
                      </span>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          setHookOverrides((prev) => ({
                            ...prev,
                            [aiModalClip.id]: aiMeta.hook_overlay,
                          }));
                          setBurnHook(true);
                          toast.success("Applied hook overlay to clip!");
                        }}
                      >
                        Apply Hook
                      </Button>
                    </div>
                  </div>

                  <div className="space-y-2">
                    <div className="cf-label mb-1">Viral Titles</div>
                    {aiMeta.titles.map((t, i) => (
                      <div
                        key={i}
                        className="p-2.5 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between gap-2"
                      >
                        <span className="text-cf-text">{t}</span>
                        <button
                          type="button"
                          onClick={async () => {
                            await navigator.clipboard.writeText(t);
                            setCopiedTitleIdx(i);
                            setTimeout(() => setCopiedTitleIdx(null), 1500);
                          }}
                          className="p-1 rounded text-cf-dim hover:text-cf-accent transition-colors"
                          aria-label="Copy title"
                        >
                          {copiedTitleIdx === i ? (
                            <Check className="w-3.5 h-3.5 text-cf-accent" />
                          ) : (
                            <Copy className="w-3.5 h-3.5" />
                          )}
                        </button>
                      </div>
                    ))}
                  </div>

                  <div>
                    <div className="cf-label mb-1">Description &amp; Hashtags</div>
                    <p className="text-cf-muted leading-relaxed">{aiMeta.description}</p>
                    <div className="flex flex-wrap gap-1.5 mt-2">
                      {aiMeta.hashtags.map((h) => (
                        <span
                          key={h}
                          className="cf-badge-mono bg-cf-raised border-cf-border text-cf-accent"
                        >
                          {h}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}

      <ScrollControls
        sections={
          activeTab === "clips"
            ? [
                { id: "s1-player", label: "Player" },
                { id: "s1-clips", label: "Clips" },
                { id: "s1-export", label: "Export Studio" },
              ]
            : []
        }
      />
      {phoneTarget && (
        <SendToPhoneModal target={phoneTarget} onClose={() => setPhoneTarget(null)} />
      )}
      {youtubeTarget && (
        <YouTubePostModal target={youtubeTarget} onClose={() => setYoutubeTarget(null)} />
      )}
    </div>
  );
}

export default function ProjectStudioPage() {
  return <ProjectStudioContent />;
}
