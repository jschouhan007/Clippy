"use client";

import React, { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  ArrowLeft,
  Mic,
  Sparkles,
  Volume2,
  Loader2,
  Play,
  Plus,
  Trash2,
  Download,
  Zap,
  CheckCircle2,
  AlertCircle,
  Save,
  SlidersHorizontal,
  Square,
  Wand2,
  Check,
  Cpu,
  Smartphone,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import { SendToPhoneModal, SendToPhoneTarget } from "@/components/studio/SendToPhoneModal";
import { YouTubePostModal, YouTubePostTarget } from "@/components/studio/YouTubePostModal";
import { SmartDownloadButton } from "@/components/studio/SmartDownloadButton";
import { useProgressEta } from "@/lib/eta";
import { CAPTION_STYLE_OPTIONS, getCaptionStyleMeta } from "@/lib/styles";
import {
  CaptionAnimStyle,
  ExportFpsMode,
  ExportQualityLevel,
  ExportResolutionProfile,
  ExportVideoCodec,
  MusicTrack,
  NarrationBeat,
  NarrationPlan,
  NarrationStyle,
  NarratorVoiceId,
  NarratorVoiceSpec,
  OriginalAudioMode,
  Project,
  ProviderStatus,
  RenderJob,
  Studio2EngineSpec,
  SupportedLanguage,
  TransitionPack,
  TTSEngineChoice,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { ScrollControls } from "@/components/ui/ScrollControls";
import { useStudio } from "@/components/providers/StudioProvider";

const PLATFORMS = [
  { id: "tiktok", label: "TikTok · 9:16" },
  { id: "youtube_shorts", label: "YouTube Shorts · 9:16" },
  { id: "instagram_reels", label: "IG Reels · 9:16" },
  { id: "instagram_post", label: "Instagram · 1:1" },
  { id: "youtube", label: "YouTube Wide · 16:9" },
];

const NARRATION_STYLES: { id: NarrationStyle; label: string; desc: string }[] = [
  { id: "viral_storyteller", label: "Viral Storyteller", desc: "High-retention hook + twist pacing" },
  { id: "dramatic_doc", label: "Dramatic Documentary", desc: "Suspenseful cinematic storytelling" },
  { id: "fast_recap", label: "Fast Viral Recap", desc: "Rapid punchy summary & reactions" },
  { id: "hot_take", label: "Contrarian Hot Take", desc: "Bold opinion commentary & challenge" },
];

const TRANSITION_PACKS: { id: TransitionPack; label: string }[] = [
  { id: "viral_max", label: "Viral Max (Whip Pan + Zoom Punch + Flash)" },
  { id: "chaotic_memes", label: "High-Energy Meme (Glitch + Spin + Pixel + Flash)" },
  { id: "story_cinematic", label: "Cinematic Story (Dissolve + Zoom + Dip Black)" },
  { id: "clean_recap", label: "Clean Fast Cuts (Minimal Transitions)" },
];

const CAPTION_ANIMS: { id: CaptionAnimStyle; label: string }[] = [
  { id: "bounce", label: "Jumpy Bounce Pop" },
  { id: "pop", label: "Snap Scale Pop" },
  { id: "wiggle", label: "TikTok Wiggle" },
  { id: "glitch_reveal", label: "Glitch Reveal" },
  { id: "pulse", label: "Rhythmic Pulse" },
];

const BEAT_VFX_OPTIONS: { id: NarrationBeat["visual_effect"]; label: string }[] = [
  { id: "punch_in", label: "Punch-In Zoom" },
  { id: "zoom_in", label: "Smooth Zoom-In" },
  { id: "flash_pop", label: "Flash Pop" },
  { id: "slow_zoom", label: "Ken Burns Zoom" },
  { id: "shake", label: "Energy Shake" },
  { id: "none", label: "Clean Static" },
];

const BEAT_TX_OPTIONS: { id: NarrationBeat["transition_in"]; label: string }[] = [
  { id: "whip_pan", label: "Whip Pan" },
  { id: "zoom_punch", label: "Zoom Punch" },
  { id: "flash_tx", label: "White Flash" },
  { id: "glitch_tx", label: "Glitch RGB" },
  { id: "slide_left", label: "Slide Left" },
  { id: "slide_right", label: "Slide Right" },
  { id: "cross_dissolve", label: "Dissolve" },
  { id: "spin", label: "Radial Spin" },
  { id: "cut", label: "Hard Cut" },
];

const TTS_CHAIN_LABELS: Record<string, string> = {
  fish_audio: "Fish S3 Pro (free)",
  heygen_openrouter: "HeyGen Voice Turbo (free)",
  kokoro_local: "Kokoro ONNX",
  windows_local: "Windows Speech",
};

function fmtTime(sec: number) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function ProjectStudio2Page() {
  const params = useParams();
  const projectId = params.id as string;
  const { toast } = useStudio();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);
  const previewAbortRef = useRef<AbortController | null>(null);
  const paceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const [project, setProject] = useState<Project | null>(null);
  const [engines, setEngines] = useState<Studio2EngineSpec[]>([]);
  const [voices, setVoices] = useState<NarratorVoiceSpec[]>([]);
  const [tracks, setTracks] = useState<MusicTrack[]>([]);
  const [providerStatus, setProviderStatus] = useState<ProviderStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [voiceGenderFilter, setVoiceGenderFilter] = useState<"all" | "male" | "female">("all");
  const [lastPreviewMeta, setLastPreviewMeta] = useState<{
    provider?: string;
    model?: string;
    timingKind?: string;
  } | null>(null);

  // Script & Voice Controls
  const [plan, setPlan] = useState<NarrationPlan | null>(null);
  const [narrationLanguage, setNarrationLanguage] = useState<SupportedLanguage>("en");
  const [narrationStyle, setNarrationStyle] = useState<NarrationStyle>("viral_storyteller");
  const [targetDuration, setTargetDuration] = useState<number>(45);
  const [ttsProvider, setTtsProvider] = useState<TTSEngineChoice>("auto");
  const [voiceId, setVoiceId] = useState<NarratorVoiceId>("male_deep");
  const [voiceSpeed, setVoiceSpeed] = useState<number>(1.06);
  const [originalAudioMode, setOriginalAudioMode] = useState<OriginalAudioMode>("duck_low");

  // Trending Edits, VFX & Jumpy Caption Settings
  const [platform, setPlatform] = useState<string>("tiktok");
  const [burnCaptions, setBurnCaptions] = useState<boolean>(true);
  const [captionStyle, setCaptionStyle] = useState<string>("tiktok_pop");
  const [captionAnimation, setCaptionAnimation] = useState<CaptionAnimStyle>("bounce");
  const [captionFontSize, setCaptionFontSize] = useState<number | null>(58);
  const [transitionPack, setTransitionPack] = useState<TransitionPack>("viral_max");
  const [rapidVisualCuts, setRapidVisualCuts] = useState<boolean>(true);
  const [motionVfx, setMotionVfx] = useState<boolean>(true);
  const [transitionSfx, setTransitionSfx] = useState<boolean>(true);
  const [burnHookHeadline, setBurnHookHeadline] = useState<boolean>(true);
  const [progressBar, setProgressBar] = useState<boolean>(true);
  const [musicTrack, setMusicTrack] = useState<string>("hype_beat");

  const [qualityLevel, setQualityLevel] = useState<ExportQualityLevel>("high");
  const [resolutionProfile, setResolutionProfile] = useState<ExportResolutionProfile>("auto_source");
  const [fpsMode, setFpsMode] = useState<ExportFpsMode>("source");
  const [videoCodec, setVideoCodec] = useState<ExportVideoCodec>("h264");

  // Job & Async States
  const [generatingScript, setGeneratingScript] = useState(false);
  const [savingPlan, setSavingPlan] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [cancellingJob, setCancellingJob] = useState(false);
  const [previewingVoice, setPreviewingVoice] = useState<string | null>(null);
  const [autoAuditionPace, setAutoAuditionPace] = useState<boolean>(true);
  const [latestJob, setLatestJob] = useState<RenderJob | null>(null);
  const [phoneTarget, setPhoneTarget] = useState<SendToPhoneTarget | null>(null);
  const [youtubeTarget, setYoutubeTarget] = useState<YouTubePostTarget | null>(null);

  const isJobActive = latestJob?.status === "pending" || latestJob?.status === "running";
  const jobEta = useProgressEta(
    latestJob?.id,
    Boolean(isJobActive),
    latestJob?.progress,
    latestJob?.created_at
  );

  useEffect(() => {
    Promise.all([
      api.getProject(projectId),
      api.getStudio2Engines().catch(() => []),
      api.getStudio2Voices().catch(() => []),
      api.getStudio2Plan(projectId).catch(() => ({ available: false, plan: null })),
      api.getAudioLibrary().catch(() => ({ tracks: [] })),
      api.getLatestJob(projectId).catch(() => null),
      api.getProviderStatus().catch(() => null),
    ])
      .then(([proj, eList, vList, pRes, audioRes, job, pStat]) => {
        setProject(proj);
        setEngines(eList);
        setVoices(vList);
        if (pStat) setProviderStatus(pStat);
        if (pRes.available && pRes.plan) {
          setPlan(pRes.plan);
          if (pRes.plan.language === "hi" || pRes.plan.language === "en") {
            setNarrationLanguage(pRes.plan.language);
          }
          setVoiceId(pRes.plan.voice_id);
          setNarrationStyle(pRes.plan.style);
          setTargetDuration(pRes.plan.target_duration_sec);
        }
        if (audioRes?.tracks) setTracks(audioRes.tracks);
        if (job && job.manifest?.kind === "studio2_narrated") {
          setLatestJob(job);
        }
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => {
    if (!latestJob || !isJobActive) return;
    const t = setInterval(async () => {
      try {
        const updated = await api.getJobStatus(latestJob.id);
        setLatestJob(updated);
        if (updated.status === "done") {
          toast.success("Creator Studio 2 Narrated Reel is ready!");
        } else if (updated.status === "failed") {
          toast.error(updated.error || "Studio 2 render failed");
        } else if (updated.status === "cancelled") {
          toast.info("Studio 2 render cancelled");
        }
      } catch {
        // Ignore transient poll errors
      }
    }, 2000);
    return () => clearInterval(t);
  }, [latestJob?.id, isJobActive]);

  useEffect(() => {
    return () => {
      if (paceTimerRef.current) clearTimeout(paceTimerRef.current);
      if (previewAbortRef.current) previewAbortRef.current.abort();
      if (previewAudioRef.current) previewAudioRef.current.pause();
    };
  }, []);

  const playTtsSample = async (
    vId: NarratorVoiceId,
    customText?: string,
    speedOverride?: number
  ) => {
    if (previewAbortRef.current) {
      previewAbortRef.current.abort();
      previewAbortRef.current = null;
    }
    if (previewAudioRef.current) {
      previewAudioRef.current.pause();
      previewAudioRef.current = null;
    }
    const controller = new AbortController();
    previewAbortRef.current = controller;
    setPreviewingVoice(vId);
    try {
      const sampleText = customText || plan?.beats?.[0]?.narration_text;
      const spd = speedOverride ?? voiceSpeed;
      const url = await api.previewStudio2Voice(
        vId,
        sampleText,
        spd,
        controller.signal,
        ttsProvider,
        (meta) => setLastPreviewMeta(meta),
        narrationLanguage
      );
      if (controller.signal.aborted) {
        URL.revokeObjectURL(url);
        return;
      }
      const audio = new Audio(url);
      previewAudioRef.current = audio;
      audio.onended = () => {
        URL.revokeObjectURL(url);
        if (previewAudioRef.current === audio) previewAudioRef.current = null;
      };
      await audio.play();
    } catch (err) {
      if ((err as Error)?.name !== "AbortError") {
        toast.error(err instanceof Error ? err.message : "Failed to synthesize preview");
      }
    } finally {
      if (previewAbortRef.current === controller) {
        previewAbortRef.current = null;
        setPreviewingVoice(null);
      }
    }
  };

  const handlePaceChange = (nextPace: number, immediateAudition = false) => {
    const clamped = Math.round(Math.max(0.75, Math.min(1.45, nextPace)) * 100) / 100;
    setVoiceSpeed(clamped);
    if (!autoAuditionPace) return;
    if (paceTimerRef.current) clearTimeout(paceTimerRef.current);
    if (immediateAudition) {
      playTtsSample(voiceId, undefined, clamped);
    } else {
      paceTimerRef.current = setTimeout(() => {
        playTtsSample(voiceId, undefined, clamped);
      }, 420);
    }
  };

  const handleGenerateScript = async () => {
    setGeneratingScript(true);
    const skipStt = !burnCaptions || captionStyle === "none";
    try {
      const generated = await api.generateStudio2Script(projectId, {
        style: narrationStyle,
        language: narrationLanguage,
        voice_id: voiceId,
        target_duration_sec: targetDuration,
        voice_speed: voiceSpeed,
        skip_transcription: skipStt,
      });
      setPlan(generated);
      toast.success(
        skipStt
          ? `Generated ${generated.beats.length}-beat visual script (~${targetDuration}s) — Whisper STT skipped!`
          : `Generated ${generated.beats.length}-beat full-video script (~${targetDuration}s target) from spoken dialogues!`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to generate narration script");
    } finally {
      setGeneratingScript(false);
    }
  };

  const handleSavePlan = async () => {
    if (!plan) return;
    setSavingPlan(true);
    try {
      const saved = await api.saveStudio2Plan(projectId, {
        ...plan,
        voice_id: voiceId,
        style: narrationStyle,
        language: narrationLanguage,
      });
      setPlan(saved);
      toast.success("Saved Studio 2 narration script & beats!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save plan");
    } finally {
      setSavingPlan(false);
    }
  };

  const handleRenderStudio2 = async () => {
    if (!plan || plan.beats.length === 0) {
      toast.error("Generate a narration script first before rendering!");
      return;
    }
    setRendering(true);
    try {
      const syncedPlan: NarrationPlan = {
        ...plan,
        voice_id: voiceId,
        style: narrationStyle,
        language: narrationLanguage,
      };
      const job = await api.startStudio2Render(projectId, {
        plan: syncedPlan,
        voice_id: voiceId,
        tts_provider: ttsProvider,
        language: narrationLanguage,
        voice_speed: voiceSpeed,
        original_audio_mode: originalAudioMode,
        platform,
        burn_captions: burnCaptions && captionStyle !== "none",
        caption_style: burnCaptions ? captionStyle : "none",
        caption_animation: captionAnimation,
        caption_font_size: captionFontSize,
        transition_pack: transitionPack,
        rapid_visual_cuts: rapidVisualCuts,
        motion_vfx: motionVfx,
        transition_sfx: transitionSfx,
        burn_hook_headline: burnHookHeadline,
        progress_bar: progressBar,
        music_track: musicTrack || null,
        quality_level: qualityLevel,
        resolution_profile: resolutionProfile,
        fps_mode: fpsMode,
        video_codec: videoCodec,
      });
      setLatestJob(job);
      toast.info("Creator Studio 2 rendering TTS narration, visual cuts, VFX & jumpy captions!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start Studio 2 render");
    } finally {
      setRendering(false);
    }
  };

  const handleCancelStudio2Job = async () => {
    if (!latestJob || cancellingJob) return;
    setCancellingJob(true);
    try {
      const cancelled = await api.cancelJob(latestJob.id);
      setLatestJob(cancelled);
      toast.info("Studio 2 render cancelled");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not cancel Studio 2 render");
    } finally {
      setCancellingJob(false);
    }
  };

  const updateBeat = (beatId: string, patch: Partial<NarrationBeat>) => {
    if (!plan) return;
    setPlan({
      ...plan,
      beats: plan.beats.map((b) => (b.id === beatId ? { ...b, ...patch } : b)),
    });
  };

  const addCustomBeat = () => {
    if (!plan || !project) return;
    const dur = project.duration || 30;
    const s = Math.max(0, Math.min(dur - 4, plan.beats[plan.beats.length - 1]?.source_end || 0));
    const e = Math.min(dur, s + 6);
    const nextOrder = plan.beats.length;
    setPlan({
      ...plan,
      beats: [
        ...plan.beats,
        {
          id: `beat_${Date.now().toString().slice(-5)}`,
          order: nextOrder,
          role: "escalation",
          narration_text: "Watch what happens next right in this moment!",
          source_start: Math.round(s * 10) / 10,
          source_end: Math.round(e * 10) / 10,
          dialogue_context: "Custom visual beat",
          visual_effect: "zoom_in",
          transition_in: "whip_pan",
        },
      ],
    });
  };

  const deleteBeat = (beatId: string) => {
    if (!plan || plan.beats.length <= 1) {
      toast.error("At least 1 narration beat is required.");
      return;
    }
    setPlan({
      ...plan,
      beats: plan.beats.filter((b) => b.id !== beatId).map((b, i) => ({ ...b, order: i })),
    });
  };

  const seekSourceVideo = (t: number) => {
    if (videoRef.current) {
      videoRef.current.currentTime = t;
      videoRef.current.play().catch(() => {});
    }
  };

  if (loading) {
    return (
      <div className="max-w-xl mx-auto py-16 text-center">
        <Loader2 className="w-6 h-6 animate-spin text-cf-accent mx-auto mb-2" />
        <p className="text-xs text-cf-muted">Loading Creator Studio No. 2...</p>
      </div>
    );
  }

  if (!project) {
    return (
      <div className="max-w-xl mx-auto py-16 text-center space-y-3">
        <h2 className="text-lg font-bold text-cf-text">Project Not Found</h2>
        <Link href="/studio-2">
          <Button>Back to Creator Studio 2</Button>
        </Link>
      </div>
    );
  }

  const captionMeta = getCaptionStyleMeta(captionStyle);
  const filteredVoices =
    voiceGenderFilter === "all" ? voices : voices.filter((v) => v.gender === voiceGenderFilter);
  const activeVoice = voices.find((v) => v.id === voiceId);
  const ttsChainLabel = (providerStatus?.tts_order || ["fish_audio", "heygen_openrouter", "kokoro_local", "windows_local"])
    .map((id) => TTS_CHAIN_LABELS[id] || id)
    .join(" → ");

  return (
    <div className="space-y-6 pb-20 cf-animate-enter">
      {/* Studio 2 Top Hero Bar */}
      <div className="relative overflow-hidden rounded-3xl border border-cf-border/90 bg-gradient-to-br from-cf-panel via-cf-panel to-cf-moss/45 p-5 sm:p-6 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.65)]">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-xs font-mono text-cf-dim">
              <Link
                href="/studio-2"
                className="hover:text-cf-accent inline-flex items-center gap-1 font-sans font-medium text-cf-muted transition-colors"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> Studio 2 Hub
              </Link>
              <span>/</span>
              <span className="text-cf-accent font-semibold">AI Narrator Reels</span>
              <span>·</span>
              <span className="truncate">{project.name}</span>
            </div>
            <h1 className="text-xl sm:text-2xl font-bold tracking-[-0.03em] text-cf-text flex items-center gap-2.5">
              <span className="p-2 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent shrink-0">
                <Mic className="w-4 h-4" />
              </span>
              Creator Studio No. 2 — AI Narrated High-Retention Edits
            </h1>
            <div className="flex flex-wrap items-center gap-2 pt-1 text-[11px] font-mono text-cf-muted">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-cf-panel/90 border border-cf-border text-cf-accent">
                <Cpu className="w-3 h-3" /> TTS Chain: {ttsChainLabel}
              </span>
              {activeVoice && (
                <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-cf-moss/75 border border-cf-accent/35 text-cf-text">
                  Voice: <strong>{activeVoice.name}</strong> ({voiceSpeed.toFixed(2)}x) · Engine:{" "}
                  <strong className="text-cf-accent">{engines.find((e) => e.id === ttsProvider)?.name || ttsProvider}</strong>
                </span>
              )}
            </div>
          </div>

          <Link
            href={`/projects/${projectId}`}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-full bg-cf-raised/90 border border-cf-border text-xs font-semibold text-cf-text hover:border-cf-accent/55 hover:text-cf-accent transition-all shrink-0 shadow-sm"
          >
            Switch to Creator Studio 1 (Clipper)
          </Link>
        </div>
      </div>

      {/* STEP 1 HERO: AI Voice Model Engines (Fish S3 Pro, HeyGen Voice Turbo, Local) + Speaker Profiles + Pace */}
      <Card id="s2-voices" className="p-5 sm:p-6 space-y-5 scroll-mt-20 border-cf-accent/30">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3.5 border-b border-cf-border/80">
          <div>
            <div className="flex items-center gap-2">
              <span className="cf-badge-mono bg-cf-accent text-cf-accent-ink border-cf-accent font-bold">
                STEP 1
              </span>
              <h2 className="text-base font-bold text-cf-text">
                Choose AI Voice Engine Model &amp; Narrator Voice
              </h2>
            </div>
            <p className="text-xs text-cf-muted mt-1">
              Pick <strong>Fish Audio S3 Pro (free)</strong>, <strong>HeyGen Voice Turbo (free)</strong>, <strong>Auto Chain</strong>, or <strong>Local Offline</strong>, then choose your speaker style and speed below.
            </p>
          </div>

          {lastPreviewMeta?.provider && (
            <div className="px-3 py-1 rounded-full bg-cf-deep border border-cf-accent/40 text-[11px] font-mono text-cf-text">
              Last Test: <strong className="text-cf-accent">{lastPreviewMeta.provider}</strong>{" "}
              <span className="text-cf-muted">({lastPreviewMeta.model})</span>
            </div>
          )}
        </div>

        {/* 1A: Explicit Voice Engine / AI Model Selector (Fish S3 Pro, HeyGen Voice Turbo, Local) */}
        <div className="space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
              1A · AI Voice Model / API Engine
            </span>
            <span className="text-[11px] font-mono text-cf-dim">
              Automatic fallback keeps renders working even if a free tier rate-limits
            </span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            {engines.map((eng) => {
              const selected = ttsProvider === eng.id;
              return (
                <button
                  key={eng.id}
                  type="button"
                  onClick={() => setTtsProvider(eng.id)}
                  className={`text-left p-3.5 rounded-2xl border transition-all duration-150 cursor-pointer flex flex-col justify-between gap-2.5 ${
                    selected
                      ? "bg-cf-moss border-cf-accent ring-1 ring-cf-accent/55 shadow-[0_0_24px_-10px_rgb(var(--cf-accent)/0.55)]"
                      : "bg-cf-deep/90 border-cf-border hover:border-cf-accent/45 hover:bg-cf-raised/40"
                  }`}
                >
                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="text-xs font-bold text-cf-text flex items-center gap-1.5 truncate">
                        {selected && <Check className="w-3.5 h-3.5 text-cf-accent shrink-0" />}
                        <span className="truncate">{eng.name}</span>
                      </span>
                    </div>
                    <div className="text-[10px] font-mono text-cf-accent truncate" title={eng.model_id}>
                      {eng.model_id}
                    </div>
                    <p className="text-[10px] text-cf-muted line-clamp-2 leading-snug">{eng.tagline}</p>
                  </div>
                  <div className="flex items-center justify-between gap-1 pt-1.5 border-t border-cf-border/40 text-[10px] font-mono">
                    <span className="text-cf-dim">{eng.is_remote ? "Cloud Free" : "100% Local"}</span>
                    <span
                      className={`px-2 py-0.5 rounded-full uppercase border ${
                        eng.state === "available" || eng.state === "configured"
                          ? "text-cf-accent border-cf-accent/40 bg-cf-panel"
                          : eng.state === "rate-limited" || eng.state === "error"
                          ? "text-cf-warn border-cf-warn/40 bg-cf-warn/10"
                          : "text-cf-dim border-cf-border bg-cf-panel"
                      }`}
                    >
                      {eng.state}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* 1B: Speaker Voice Profiles Filter + Grid */}
        <div className="space-y-3 pt-3 border-t border-cf-border/60">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
              1B · Narrator Language (EN / HI) &amp; Persona
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1 bg-cf-deep p-1 rounded-full border border-cf-border text-xs">
                {(
                  [
                    { id: "en", label: "English" },
                    { id: "hi", label: "Hindi (हिन्दी)" },
                  ] as const
                ).map((langOpt) => (
                  <button
                    key={langOpt.id}
                    type="button"
                    onClick={() => setNarrationLanguage(langOpt.id)}
                    className={`px-3 py-1 rounded-full font-medium transition-all cursor-pointer ${
                      narrationLanguage === langOpt.id
                        ? "bg-cf-accent text-cf-accent-ink font-semibold"
                        : "text-cf-muted hover:text-cf-text"
                    }`}
                  >
                    {langOpt.label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1 bg-cf-deep p-1 rounded-full border border-cf-border text-xs">
              {(
                [
                  { id: "all", label: `All (${voices.length})` },
                  { id: "male", label: `Male (${voices.filter((v) => v.gender === "male").length})` },
                  { id: "female", label: `Female (${voices.filter((v) => v.gender === "female").length})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setVoiceGenderFilter(tab.id)}
                  className={`px-3 py-1 rounded-full font-medium transition-all cursor-pointer ${
                    voiceGenderFilter === tab.id
                      ? "bg-cf-raised text-cf-accent border border-cf-accent/40 font-semibold"
                      : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {filteredVoices.map((v) => {
            const active = voiceId === v.id;
            return (
              <div
                key={v.id}
                role="button"
                tabIndex={0}
                onClick={() => setVoiceId(v.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setVoiceId(v.id);
                  }
                }}
                className={`p-3.5 rounded-2xl border cursor-pointer transition-all duration-150 flex flex-col justify-between gap-2.5 ${
                  active
                    ? "bg-cf-moss border-cf-accent ring-1 ring-cf-accent/55 shadow-sm"
                    : "bg-cf-deep/90 border-cf-border hover:border-cf-accent/45 hover:bg-cf-raised/35"
                }`}
              >
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-cf-text flex items-center gap-1.5 truncate">
                      {active && <Check className="w-3.5 h-3.5 text-cf-accent shrink-0" />}
                      <span className="truncate">{v.name}</span>
                    </span>
                    <span className="cf-badge-mono text-[10px] uppercase bg-cf-panel border-cf-border text-cf-accent shrink-0">
                      {v.gender}
                    </span>
                  </div>
                  <p className="text-[11px] text-cf-muted line-clamp-2">{v.tagline}</p>
                </div>

                <div className="flex items-center justify-between gap-2 pt-1 border-t border-cf-border/50">
                  <span className="text-[10px] font-mono text-cf-dim">
                    {active ? "Selected Voice" : "Click to Select"}
                  </span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setVoiceId(v.id);
                      playTtsSample(v.id);
                    }}
                    disabled={previewingVoice === v.id}
                    className="px-2.5 py-1 rounded-md bg-cf-panel border border-cf-border hover:border-cf-accent text-[11px] font-medium text-cf-accent inline-flex items-center gap-1 cursor-pointer"
                    title="Listen to voice sample"
                  >
                    {previewingVoice === v.id ? (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    ) : (
                      <Volume2 className="w-3 h-3" />
                    )}
                    Test Audio
                  </button>
                </div>
              </div>
            );
          })}
          </div>
        </div>

        {/* Clean Horizontal Speech Pace + Source Audio Mix Bar */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 p-4 rounded-2xl bg-cf-deep/90 border border-cf-border items-center">
          <div className="lg:col-span-5 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-cf-text">Speech Voice Pace (Live Audition)</span>
              <span className="font-mono font-bold text-cf-accent">{voiceSpeed.toFixed(2)}x</span>
            </div>
            <input
              type="range"
              min={0.75}
              max={1.45}
              step={0.05}
              value={voiceSpeed}
              onChange={(e) => handlePaceChange(Number(e.target.value), false)}
              onPointerUp={() => {
                if (autoAuditionPace) playTtsSample(voiceId, undefined, voiceSpeed);
              }}
              onKeyUp={(e) => {
                if (
                  autoAuditionPace &&
                  ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)
                ) {
                  playTtsSample(voiceId, undefined, voiceSpeed);
                }
              }}
              aria-label="Speech Voice Pace"
              className="w-full accent-cf-accent cursor-pointer"
            />
          </div>

          <div className="lg:col-span-4 flex flex-wrap items-center gap-1.5">
            {[
              { v: 0.85, lbl: "0.85x Slow" },
              { v: 1.0, lbl: "1.0x" },
              { v: 1.1, lbl: "1.1x" },
              { v: 1.25, lbl: "1.25x Fast" },
              { v: 1.4, lbl: "1.4x" },
            ].map((p) => (
              <button
                key={p.v}
                type="button"
                onClick={() => handlePaceChange(p.v, true)}
                className={`px-2 py-1 rounded text-[11px] font-mono border transition-colors cursor-pointer ${
                  Math.abs(voiceSpeed - p.v) < 0.02
                    ? "bg-cf-moss text-cf-accent border-cf-accent/50 font-semibold"
                    : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text"
                }`}
              >
                {p.lbl}
              </button>
            ))}
            <button
              type="button"
              onClick={() => playTtsSample(voiceId, undefined, voiceSpeed)}
              disabled={Boolean(previewingVoice)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-cf-panel border border-cf-border hover:border-cf-accent text-[11px] font-medium text-cf-accent cursor-pointer"
            >
              <Volume2 className="w-3 h-3" />
              Hear Pace
            </button>
          </div>

          <div className="lg:col-span-3 space-y-1.5">
            <select
              value={originalAudioMode}
              onChange={(e) => setOriginalAudioMode(e.target.value as OriginalAudioMode)}
              aria-label="Source Video Audio Mix"
              className="cf-select text-xs py-1.5"
            >
              <option value="duck_low">Source Audio: Ducked (-18dB)</option>
              <option value="duck_medium">Source Audio: Soft Blend (-12dB)</option>
              <option value="mute">Source Audio: Muted</option>
            </select>
            <label className="flex items-center gap-2 text-[11px] text-cf-muted cursor-pointer">
              <input
                type="checkbox"
                checked={autoAuditionPace}
                onChange={(e) => setAutoAuditionPace(e.target.checked)}
                className="cf-checkbox"
              />
              <span>Auto-speak sample on pace change</span>
            </label>
          </div>
        </div>

        <div className="cf-step-footer">
          <span className="text-xs text-cf-muted">
            Selected: <strong className="text-cf-text">{activeVoice?.name || voiceId}</strong> @ {voiceSpeed.toFixed(2)}x ({narrationLanguage.toUpperCase()})
          </span>
          <button
            type="button"
            onClick={() => document.getElementById("s2-script")?.scrollIntoView({ behavior: "smooth", block: "start" })}
            className="cf-cta-next"
          >
            Next: Step 2 — Script &amp; Visual Beats ↓
          </button>
        </div>
      </Card>

      {/* Main 2-Column Workspace: Step 2 (Script & Beats) + Step 3 (Captions, VFX & Render) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* LEFT COLUMN (7 cols): Source Reference, Render Output, Style/Duration Generator & Beats */}
        <div id="s2-script" className="lg:col-span-7 space-y-5 scroll-mt-20">
          {/* Source Preview Player */}
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-2 text-xs text-cf-muted">
              <span className="font-semibold text-cf-text">Source Video Reference</span>
              <span className="font-mono">{fmtTime(project.duration || 0)}</span>
            </div>
            <div className="bg-black rounded-2xl overflow-hidden border border-cf-border aspect-video max-h-[300px] flex items-center justify-center shadow-inner">
              <video
                ref={videoRef}
                src={api.getProxyUrl(project.id)}
                controls
                playsInline
                className="w-full h-full object-contain"
              />
            </div>
          </Card>

          {/* Active Render Job / Completed Output Card */}
          {latestJob && (
            <Card className="p-4 sm:p-5 space-y-3 border-cf-accent/35 bg-cf-moss/50">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-sm font-semibold text-cf-text min-w-0">
                  {isJobActive ? (
                    <Loader2 className="w-4 h-4 animate-spin text-cf-accent shrink-0" />
                  ) : latestJob.status === "failed" ? (
                    <AlertCircle className="w-4 h-4 text-cf-error shrink-0" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0" />
                  )}
                  <span className="truncate">
                    {latestJob.stage_message || `Status: ${latestJob.status}`}
                  </span>
                </div>
                <div className="flex items-center gap-2 shrink-0 text-xs font-mono">
                  {isJobActive && jobEta.etaText && (
                    <span className="px-2 py-0.5 rounded bg-cf-deep border border-cf-border text-cf-text">
                      {jobEta.etaText}
                    </span>
                  )}
                  <span className="text-cf-accent font-semibold">
                    {Math.round((latestJob.progress || 0) * 100)}%
                  </span>
                  {isJobActive && (
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={handleCancelStudio2Job}
                      disabled={cancellingJob}
                    >
                      {cancellingJob ? (
                        <Loader2 className="w-3 h-3 animate-spin" />
                      ) : (
                        <Square className="w-3 h-3 fill-current" />
                      )}
                      Cancel Render
                    </Button>
                  )}
                </div>
              </div>

              {isJobActive && <Progress value={Math.round((latestJob.progress || 0) * 100)} max={100} />}

              {latestJob.status === "done" && (latestJob.output_paths?.length || 0) > 0 && (
                <div className="pt-2 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="space-y-0.5">
                      <span className="text-xs font-semibold text-cf-accent block">
                        Studio 2 Narrated Reel Ready
                      </span>
                      {latestJob.manifest?.tts_provider && (
                        <span className="text-[10px] font-mono text-cf-muted block">
                          Voice Engine: {latestJob.manifest.tts_provider} ({latestJob.manifest.tts_model || "default"}) · Timing: {latestJob.manifest.timing_kind === "provider_exact" ? "Provider Word-Exact" : "Estimated Alignment"}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setPhoneTarget({
                            jobId: latestJob.id,
                            clipIndex: 0,
                            title: plan?.title || `${project.name} · Narrated Reel`,
                            defaultCaption:
                              plan?.hook_headline ||
                              plan?.beats?.[0]?.narration_text?.slice(0, 220) ||
                              "",
                          })
                        }
                      >
                        <Smartphone className="w-3.5 h-3.5 text-cf-accent" />
                        Send to phone
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setYoutubeTarget({
                            jobId: latestJob.id,
                            clipIndex: 0,
                            title: plan?.title || `${project.name} · Narrated Reel`,
                            defaultCaption:
                              plan?.hook_headline ||
                              plan?.beats?.[0]?.narration_text?.slice(0, 220) ||
                              "",
                            sourceStudio: "Studio 2",
                          })
                        }
                        title="Publish MP4 directly to YouTube"
                      >
                        <Youtube className="w-3.5 h-3.5 text-red-400" />
                        YouTube
                      </Button>
                      <SmartDownloadButton
                        sourceUrl={api.getDownloadUrl(latestJob.id, 0)}
                        fileName={`studio2_narrated_${latestJob.id.slice(0, 6)}.mp4`}
                        studio="studio2"
                        label="Download MP4"
                        title="Save into ClipCat Clips/Studio 2/"
                        className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
                      />
                    </div>
                  </div>
                  <div className="bg-black rounded-xl overflow-hidden border border-cf-border max-w-sm mx-auto aspect-[9/16]">
                    <video
                      src={api.getDownloadUrl(latestJob.id, 0)}
                      controls
                      playsInline
                      className="w-full h-full object-contain"
                    />
                  </div>
                </div>
              )}
            </Card>
          )}

          {/* STEP 2: AI Script Settings + Beat Editor */}
          <Card className="p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-cf-border">
              <div>
                <div className="flex items-center gap-2">
                  <span className="cf-badge-mono bg-cf-accent text-cf-accent-ink border-cf-accent font-bold">
                    STEP 2
                  </span>
                  <h2 className="text-base font-bold text-cf-text flex items-center gap-1.5">
                    <Wand2 className="w-4 h-4 text-cf-accent" />
                    AI Narration Script &amp; Visual Cut Beats
                  </h2>
                </div>
                <p className="text-xs text-cf-muted mt-0.5">
                  Reads dialogues across the whole video ({fmtTime(project.duration || 0)}) and builds a length-matched script.
                  {plan && (
                    <span className="ml-2 font-mono text-cf-accent">
                      · {plan.beats.length} beats ·{" "}
                      {plan.beats.reduce(
                        (acc, b) => acc + b.narration_text.trim().split(/\s+/).filter(Boolean).length,
                        0
                      )}{" "}
                      words (Est.{" "}
                      {fmtTime(
                        Math.max(
                          1,
                          Math.round(
                            plan.beats.reduce(
                              (acc, b) => acc + b.narration_text.trim().split(/\s+/).filter(Boolean).length,
                              0
                            ) /
                              (2.45 * voiceSpeed)
                          )
                        )
                      )}{" "}
                      spoken @ {voiceSpeed.toFixed(2)}x)
                    </span>
                  )}
                </p>
              </div>
              <div className="text-[11px] font-mono text-cf-dim">
                Configure style &amp; duration below first
              </div>
            </div>

            {/* Inline Style & Target Duration Controls */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 p-4 rounded-2xl bg-cf-deep/90 border border-cf-border">
              <div>
                <label className="cf-label">Narrative Style (Whole Video Story)</label>
                <select
                  value={narrationStyle}
                  onChange={(e) => setNarrationStyle(e.target.value as NarrationStyle)}
                  className="cf-select text-xs"
                >
                  {NARRATION_STYLES.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label} — {s.desc}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-cf-text">Clip Target Speech Duration</span>
                  <span className="font-mono font-semibold text-cf-accent">
                    {targetDuration}s (~{Math.round(targetDuration * 2.45 * voiceSpeed)} words)
                  </span>
                </div>
                <input
                  type="range"
                  min={15}
                  max={180}
                  step={5}
                  value={targetDuration}
                  onChange={(e) => setTargetDuration(Number(e.target.value))}
                  aria-label="Clip Target Speech Duration"
                  className="w-full accent-cf-accent cursor-pointer"
                />
                <div className="flex flex-wrap gap-1.5">
                  {[25, 30, 45, 60, 90, 120].map((sec) => (
                    <button
                      key={sec}
                      type="button"
                      onClick={() => setTargetDuration(sec)}
                      className={`px-2 py-0.5 rounded text-[11px] font-mono border transition-colors cursor-pointer ${
                        targetDuration === sec
                          ? "bg-cf-moss text-cf-accent border-cf-accent/50 font-semibold"
                          : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text"
                      }`}
                    >
                      {sec}s
                    </button>
                  ))}
                </div>
                <label className="flex items-center gap-2 pt-1 text-[11px] text-cf-muted cursor-pointer">
                  <input
                    type="checkbox"
                    checked={!burnCaptions || captionStyle === "none"}
                    onChange={(e) => {
                      const noCaps = e.target.checked;
                      setBurnCaptions(!noCaps);
                      if (noCaps) {
                        setCaptionStyle("none");
                      } else if (captionStyle === "none") {
                        setCaptionStyle("tiktok_pop");
                      }
                    }}
                    className="accent-cf-accent"
                  />
                  <span>No Captions (Fast Mode · Skip Whisper STT &amp; caption burn)</span>
                </label>
              </div>
            </div>

            {!plan ? (
              <div className="py-10 text-center space-y-3 border border-dashed border-cf-border rounded-xl bg-cf-deep/50 px-4">
                <Mic className="w-8 h-8 text-cf-accent mx-auto" />
                <div className="text-sm font-semibold text-cf-text">
                  No AI Narration Script Generated Yet
                </div>
                <p className="text-xs text-cf-muted max-w-md mx-auto">
                  Select a voice model above, pick your style &amp; target duration, then click{" "}
                  <strong>&ldquo;Analyze Dialogues &amp; Write Script&rdquo;</strong>.
                </p>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 rounded-lg bg-cf-deep border border-cf-border">
                  <div>
                    <label className="cf-label">Top Screen Hook Headline</label>
                    <input
                      type="text"
                      value={plan.hook_headline}
                      onChange={(e) => setPlan({ ...plan, hook_headline: e.target.value })}
                      placeholder="BOLD OPENING HOOK"
                      className="cf-input text-xs"
                    />
                  </div>
                  <div>
                    <label className="cf-label">Reel Title</label>
                    <input
                      type="text"
                      value={plan.title}
                      onChange={(e) => setPlan({ ...plan, title: e.target.value })}
                      className="cf-input text-xs"
                    />
                  </div>
                </div>

                {/* Beats List */}
                <div className="space-y-3">
                  {plan.beats.map((beat, idx) => (
                    <div
                      key={beat.id}
                      className="p-4 rounded-2xl bg-cf-deep/90 border border-cf-border space-y-3 hover:border-cf-border/100 transition-colors"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent uppercase text-[10px]">
                            Beat {idx + 1} · {beat.role}
                          </span>
                          <button
                            type="button"
                            onClick={() => seekSourceVideo(beat.source_start)}
                            className="inline-flex items-center gap-1 text-[11px] font-mono text-cf-muted hover:text-cf-accent transition-colors"
                            title="Jump to source clip moment"
                          >
                            <Play className="w-3 h-3" />
                            {fmtTime(beat.source_start)} → {fmtTime(beat.source_end)}
                          </button>
                          <button
                            type="button"
                            onClick={() => playTtsSample(voiceId, beat.narration_text, voiceSpeed)}
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-cf-panel border border-cf-border text-[10px] font-medium text-cf-accent hover:border-cf-accent transition-colors"
                            title="Listen to this beat spoken aloud at the current voice & pace"
                          >
                            <Volume2 className="w-3 h-3" />
                            Listen
                          </button>
                        </div>

                        <button
                          type="button"
                          onClick={() => deleteBeat(beat.id)}
                          className="p-1 text-cf-dim hover:text-cf-error transition-colors"
                          title="Remove beat"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>

                      {beat.dialogue_context && (
                        <p className="text-[11px] text-cf-dim italic line-clamp-2">
                          Spoken dialogue: &ldquo;{beat.dialogue_context}&rdquo;
                        </p>
                      )}

                      <div>
                        <label className="cf-label mb-1">Narrator TTS Script Line</label>
                        <textarea
                          rows={2}
                          value={beat.narration_text}
                          onChange={(e) => updateBeat(beat.id, { narration_text: e.target.value })}
                          className="cf-input text-xs leading-relaxed"
                        />
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                        <div>
                          <label className="cf-label">Src In (s)</label>
                          <input
                            type="number"
                            step={0.5}
                            min={0}
                            value={beat.source_start}
                            onChange={(e) =>
                              updateBeat(beat.id, { source_start: Math.max(0, Number(e.target.value)) })
                            }
                            className="cf-input font-mono text-xs py-1"
                          />
                        </div>
                        <div>
                          <label className="cf-label">Src Out (s)</label>
                          <input
                            type="number"
                            step={0.5}
                            min={0.5}
                            value={beat.source_end}
                            onChange={(e) =>
                              updateBeat(beat.id, {
                                source_end: Math.max(beat.source_start + 0.5, Number(e.target.value)),
                              })
                            }
                            className="cf-input font-mono text-xs py-1"
                          />
                        </div>
                        <div>
                          <label className="cf-label">Visual VFX</label>
                          <select
                            value={beat.visual_effect}
                            onChange={(e) =>
                              updateBeat(beat.id, {
                                visual_effect: e.target.value as NarrationBeat["visual_effect"],
                              })
                            }
                            className="cf-select text-xs py-1"
                          >
                            {BEAT_VFX_OPTIONS.map((o) => (
                              <option key={o.id} value={o.id}>
                                {o.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label className="cf-label">Transition In</label>
                          <select
                            value={beat.transition_in}
                            onChange={(e) =>
                              updateBeat(beat.id, {
                                transition_in: e.target.value as NarrationBeat["transition_in"],
                              })
                            }
                            className="cf-select text-xs py-1"
                          >
                            {BEAT_TX_OPTIONS.map((o) => (
                              <option key={o.id} value={o.id}>
                                {o.label}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <Button size="sm" variant="secondary" onClick={addCustomBeat} className="w-full">
                  <Plus className="w-3.5 h-3.5" />
                  Add Narration Beat
                </Button>
              </div>
            )}

            <div className="cf-step-footer">
              <div className="flex flex-wrap items-center gap-2">
                {plan && (
                  <Button size="sm" variant="secondary" onClick={handleSavePlan} disabled={savingPlan}>
                    {savingPlan ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                    Save Script Edits
                  </Button>
                )}
                <Button size="sm" variant={plan ? "secondary" : "primary"} onClick={handleGenerateScript} disabled={generatingScript}>
                  {generatingScript ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="w-3.5 h-3.5" />
                  )}
                  {plan ? "Regenerate Script" : "Analyze Dialogues & Write Script"}
                </Button>
              </div>
              {plan && (
                <button
                  type="button"
                  onClick={() => document.getElementById("s2-render")?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  className="cf-cta-next"
                >
                  Next: Step 3 — Captions, VFX &amp; Render →
                </button>
              )}
            </div>
          </Card>
        </div>

        {/* RIGHT COLUMN (5 cols): STEP 3 — Captions, Transitions, VFX & Render (Independently scrollable sticky sidebar) */}
        <div
          id="s2-render"
          className="lg:col-span-5 lg:sticky lg:top-20 lg:max-h-[calc(100vh-5.5rem)] lg:overflow-y-auto lg:pr-1.5 space-y-5 scroll-mt-20"
        >
          <Card className="p-4 sm:p-5 space-y-5">
            <div className="flex items-center gap-2 pb-3 border-b border-cf-border">
              <span className="cf-badge-mono bg-cf-accent text-cf-accent-ink border-cf-accent font-bold">
                STEP 3
              </span>
              <SlidersHorizontal className="w-4 h-4 text-cf-accent" />
              <h2 className="text-base font-bold text-cf-text">Captions, Trending VFX &amp; Render</h2>
            </div>

            {/* Jumpy TTS-Synced Captions */}
            <div className="space-y-3 p-3.5 rounded-2xl bg-cf-deep/90 border border-cf-border">
              <div className="flex items-center justify-between text-[11px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
                <span>Jumpy TTS Narration Captions</span>
                <label className="inline-flex items-center gap-1.5 text-[10px] font-mono text-cf-text cursor-pointer normal-case">
                  <input
                    type="checkbox"
                    checked={burnCaptions && captionStyle !== "none"}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setBurnCaptions(on);
                      if (!on) setCaptionStyle("none");
                      else if (captionStyle === "none") setCaptionStyle("tiktok_pop");
                    }}
                    className="accent-cf-accent"
                  />
                  <span>{burnCaptions && captionStyle !== "none" ? "Captions ON" : "Captions OFF"}</span>
                </label>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="cf-label">Caption Look</label>
                  <select
                    value={burnCaptions ? captionStyle : "none"}
                    onChange={(e) => {
                      const v = e.target.value;
                      setCaptionStyle(v);
                      setBurnCaptions(v !== "none");
                    }}
                    className="cf-select text-xs"
                  >
                    <option value="none">No Captions (Fast · Skip STT)</option>
                    {CAPTION_STYLE_OPTIONS.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="cf-label">Jump Animation</label>
                  <select
                    value={captionAnimation}
                    disabled={!burnCaptions || captionStyle === "none"}
                    onChange={(e) => setCaptionAnimation(e.target.value as CaptionAnimStyle)}
                    className="cf-select text-xs disabled:opacity-45"
                  >
                    {CAPTION_ANIMS.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {captionMeta && (
                <div className="px-2.5 py-2 rounded bg-black/90 border border-cf-border/70 text-center">
                  <span
                    className={`text-sm font-extrabold tracking-tight ${narrationLanguage === "en" ? "uppercase" : ""}`}
                    style={{ color: captionMeta.primaryHex }}
                  >
                    {narrationLanguage === "hi" ? "आगे क्या हुआ " : "WAIT FOR "}
                    <span style={{ color: captionMeta.accentHex }}>
                      {narrationLanguage === "hi" ? "ज़रा देखिए! 🔥" : "THIS! 🔥"}
                    </span>
                  </span>
                </div>
              )}

              <div>
                <div className="flex items-center justify-between text-[11px] text-cf-muted mb-1">
                  <span>Caption Font Size</span>
                  <span className="font-mono text-cf-text">{captionFontSize || 58}px</span>
                </div>
                <input
                  type="range"
                  min={34}
                  max={82}
                  step={2}
                  value={captionFontSize || 58}
                  onChange={(e) => setCaptionFontSize(Number(e.target.value))}
                  className="w-full accent-cf-accent cursor-pointer"
                />
              </div>
            </div>

            {/* Trending Visuals, Transitions & Music */}
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="cf-label">Format / Platform</label>
                  <select
                    value={platform}
                    onChange={(e) => setPlatform(e.target.value)}
                    className="cf-select text-xs"
                  >
                    {PLATFORMS.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="cf-label">Transition &amp; VFX Pack</label>
                  <select
                    value={transitionPack}
                    onChange={(e) => setTransitionPack(e.target.value as TransitionPack)}
                    className="cf-select text-xs"
                  >
                    {TRANSITION_PACKS.map((tp) => (
                      <option key={tp.id} value={tp.id}>
                        {tp.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="cf-label">Background Music Bed</label>
                <select
                  value={musicTrack}
                  onChange={(e) => setMusicTrack(e.target.value)}
                  className="cf-select text-xs"
                >
                  <option value="">None</option>
                  {tracks.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} ({t.bpm} BPM)
                    </option>
                  ))}
                </select>
              </div>

              <div className="p-3.5 rounded-2xl bg-cf-deep/90 border border-cf-border space-y-2.5 text-xs">
                <label className="flex items-center justify-between gap-2 cursor-pointer text-cf-text">
                  <span>Rapid 2–3s Pattern-Interrupt Visual Cuts</span>
                  <input
                    type="checkbox"
                    checked={rapidVisualCuts}
                    onChange={(e) => setRapidVisualCuts(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
                <label className="flex items-center justify-between gap-2 cursor-pointer text-cf-text">
                  <span>Dynamic Zoom / Flash Motion VFX</span>
                  <input
                    type="checkbox"
                    checked={motionVfx}
                    onChange={(e) => setMotionVfx(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
                <label className="flex items-center justify-between gap-2 cursor-pointer text-cf-text">
                  <span>Transition SFX (Whoosh &amp; Pop Hits)</span>
                  <input
                    type="checkbox"
                    checked={transitionSfx}
                    onChange={(e) => setTransitionSfx(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
                <label className="flex items-center justify-between gap-2 cursor-pointer text-cf-text">
                  <span>Burn Opening Hook Headline Banner</span>
                  <input
                    type="checkbox"
                    checked={burnHookHeadline}
                    onChange={(e) => setBurnHookHeadline(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
                <label className="flex items-center justify-between gap-2 cursor-pointer text-cf-text">
                  <span>Animated Retention Progress Bar</span>
                  <input
                    type="checkbox"
                    checked={progressBar}
                    onChange={(e) => setProgressBar(e.target.checked)}
                    className="cf-checkbox"
                  />
                </label>
              </div>

              {/* Quality / GPU Codec Controls */}
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="cf-label">Quality Tier</label>
                  <select
                    value={qualityLevel}
                    onChange={(e) => setQualityLevel(e.target.value as ExportQualityLevel)}
                    className="cf-select text-xs"
                  >
                    <option value="standard">Standard (Fast)</option>
                    <option value="high">High (Recommended)</option>
                    <option value="maximum">Maximum Master</option>
                  </select>
                </div>
                <div>
                  <label className="cf-label">Codec</label>
                  <select
                    value={videoCodec}
                    onChange={(e) => setVideoCodec(e.target.value as ExportVideoCodec)}
                    className="cf-select text-xs"
                  >
                    <option value="h264">H.264 GPU</option>
                    <option value="h265">H.265 HEVC GPU</option>
                  </select>
                </div>
              </div>
            </div>

            <Button
              size="lg"
              onClick={handleRenderStudio2}
              disabled={!plan || rendering || isJobActive}
              className="w-full"
            >
              {rendering || isJobActive ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Zap className="w-4 h-4" />
              )}
              {isJobActive
                ? `Rendering (${Math.round((latestJob?.progress || 0) * 100)}%)...`
                : "Render AI Narrated Trending Reel"}
            </Button>

            {isJobActive && (
              <Button
                size="md"
                variant="danger"
                onClick={handleCancelStudio2Job}
                disabled={cancellingJob}
                className="w-full"
              >
                {cancellingJob ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Square className="w-3.5 h-3.5 fill-current" />
                )}
                Cancel Active Render
              </Button>
            )}
          </Card>
        </div>
      </div>

      <ScrollControls
        sections={[
          { id: "s2-voices", label: "1. Voices" },
          { id: "s2-script", label: "2. Script & Beats" },
          { id: "s2-render", label: "3. FX & Render" },
        ]}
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
