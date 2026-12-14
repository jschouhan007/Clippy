import {
  AnalyticsSummary,
  CandidateClip,
  CharacterFocusPlan,
  ClipAnalyticsItem,
  CropOverride,
  CropPreviewResponse,
  DiarizationResult,
  EditStyle,
  ExportFpsMode,
  ExportQualityLevel,
  ExportResolutionProfile,
  ExportVideoCodec,
  FrameFacesResponse,
  FxPreview,
  MusicTrack,
  PickFaceResponse,
  ProbedUrlInfo,
  Project,
  ProjectBranding,
  ProviderStatus,
  RenderJob,
  SceneBoundary,
  SocialMetadata,
  StylePreset,
  TranscriptResponse,
} from "@/types";

const RAW_API_ORIGIN = (process.env.NEXT_PUBLIC_API_BASE_URL || "").trim().replace(/\/+$/, "");
const API_BASE = RAW_API_ORIGIN
  ? RAW_API_ORIGIN.endsWith("/api/v1")
    ? RAW_API_ORIGIN
    : `${RAW_API_ORIGIN}/api/v1`
  : "/api/v1";

export function getActiveApiBase(): string {
  return API_BASE;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  redirect?: string;
  constructor(message: string, status: number, code?: string, redirect?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.redirect = redirect;
  }
}

async function request<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const url = `${API_BASE}${endpoint}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      Accept: "application/json",
      ...options?.headers,
    },
  });

  if (!res.ok) {
    let errorMsg = `API error ${res.status}: ${res.statusText}`;
    let errCode: string | undefined;
    let errRedirect: string | undefined;
    try {
      const errorJson = await res.json();
      if (errorJson.detail) {
        if (typeof errorJson.detail === "string") {
          errorMsg = errorJson.detail;
        } else if (typeof errorJson.detail === "object") {
          errorMsg = String(errorJson.detail.message || JSON.stringify(errorJson.detail));
          errCode = errorJson.detail.code;
          errRedirect = errorJson.detail.redirect;
        }
      }
    } catch {
      // ignore
    }
    throw new ApiError(errorMsg, res.status, errCode, errRedirect);
  }

  if (res.status === 204) {
    return {} as T;
  }

  return res.json();
}

export const api = {
  // Projects
  listProjects: () => request<Project[]>("/projects"),
  getProject: (id: string) => request<Project>(`/projects/${id}`),
  createProject: (name: string) =>
    request<Project>("/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    }),
  probeVideoUrl: (url: string) =>
    request<ProbedUrlInfo>("/projects/probe-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    }),
  createProjectFromUrl: (payload: {
    url: string;
    name?: string;
    max_height?: number | null;
    trim_start?: number | null;
    trim_end?: number | null;
  }) =>
    request<Project>("/projects/from-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: "DELETE" }),

  // Media Asset, Local Path Import & Pre-Processing Trim
  importLocalAsset: (
    projectId: string,
    payload: { local_path: string; trim_start?: number | null; trim_end?: number | null }
  ) =>
    request<Project>(`/projects/${projectId}/import-local`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadAsset: (
    projectId: string,
    file: File,
    onProgress?: (pct: number, loaded: number, total: number) => void,
    trimRange?: { start?: number | null; end?: number | null }
  ): Promise<Project> => {
    const formData = new FormData();
    formData.append("file", file);
    if (trimRange?.start !== undefined && trimRange?.start !== null) {
      formData.append("trim_start", String(trimRange.start));
    }
    if (trimRange?.end !== undefined && trimRange?.end !== null) {
      formData.append("trim_end", String(trimRange.end));
    }
    if (!onProgress || typeof XMLHttpRequest === "undefined") {
      return request<Project>(`/projects/${projectId}/assets`, {
        method: "POST",
        body: formData,
      });
    }
    return new Promise<Project>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE}/projects/${projectId}/assets`);
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.onprogress = (ev) => {
        const total = ev.lengthComputable && ev.total > 0 ? ev.total : file.size;
        const pct = total > 0 ? Math.min(99, Math.round((ev.loaded / total) * 100)) : 0;
        onProgress(pct, ev.loaded, total);
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          onProgress(100, file.size, file.size);
          try {
            resolve(JSON.parse(xhr.responseText) as Project);
          } catch {
            reject(new Error("Invalid JSON response from server"));
          }
        } else {
          let errorMsg = `API error ${xhr.status}: ${xhr.statusText}`;
          try {
            const errJson = JSON.parse(xhr.responseText);
            if (errJson?.detail) {
              errorMsg = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
            }
          } catch {
            // ignore
          }
          reject(new Error(errorMsg));
        }
      };
      xhr.onerror = () => reject(new Error("Network error during upload"));
      xhr.onabort = () => reject(new Error("Upload aborted"));
      xhr.send(formData);
    });
  },
  getProjectScenes: (projectId: string) =>
    request<{ project_id: string; scene_count: number; scenes: SceneBoundary[] }>(`/projects/${projectId}/scenes`),

  // Character Scanning & Timeline Focus
  scanCharacters: (projectId: string, force = false, maxSamples = 45) => {
    const params = new URLSearchParams({
      max_samples: maxSamples.toString(),
      force: force ? "true" : "false",
    });
    return request<CharacterFocusPlan>(`/projects/${projectId}/characters/scan?${params.toString()}`, {
      method: "POST",
    });
  },
  getCharacterFocus: (projectId: string) =>
    request<CharacterFocusPlan>(`/projects/${projectId}/characters`),
  updateCharacterFocus: (projectId: string, payload: CharacterFocusPlan) =>
    request<CharacterFocusPlan>(`/projects/${projectId}/characters`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getCharacterThumbnailUrl: (projectId: string, characterId: string) =>
    `${API_BASE}/projects/${projectId}/characters/${encodeURIComponent(characterId)}/thumbnail`,
  detectFrameFaces: (projectId: string, t: number) =>
    request<FrameFacesResponse>(`/projects/${projectId}/characters/frame-faces`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ t }),
    }),
  pickFaceAtFrame: (
    projectId: string,
    payload: { t: number; x_ratio: number; y_ratio: number; name?: string }
  ) =>
    request<PickFaceResponse>(`/projects/${projectId}/characters/pick-face`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteCharacter: (projectId: string, characterId: string) =>
    request<CharacterFocusPlan>(
      `/projects/${projectId}/characters/${encodeURIComponent(characterId)}`,
      { method: "DELETE" }
    ),

  // Branding & Audio Kit
  getBranding: (projectId: string) => request<ProjectBranding>(`/projects/${projectId}/branding`),
  updateBranding: (projectId: string, payload: Partial<ProjectBranding>) =>
    request<ProjectBranding>(`/projects/${projectId}/branding`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadLogo: async (projectId: string, file: File): Promise<ProjectBranding> => {
    const formData = new FormData();
    formData.append("file", file);
    return request<ProjectBranding>(`/projects/${projectId}/branding/logo`, {
      method: "POST",
      body: formData,
    });
  },
  getLogoUrl: (projectId: string) => `${API_BASE}/projects/${projectId}/branding/logo`,
  uploadCustomMusic: async (projectId: string, file: File): Promise<ProjectBranding> => {
    const formData = new FormData();
    formData.append("file", file);
    return request<ProjectBranding>(`/projects/${projectId}/branding/music`, {
      method: "POST",
      body: formData,
    });
  },

  // Audio Library
  getAudioLibrary: () => request<{ tracks: MusicTrack[] }>("/audio/library"),
  getAudioTrackUrl: (trackId: string) => `${API_BASE}/audio/library/${trackId}`,

  // Clips & Suggestions
  getClips: (projectId: string) => request<CandidateClip[]>(`/projects/${projectId}/clips`),
  suggestClips: (
    projectId: string,
    count = 5,
    targetDuration?: number,
    strictUnder1Min = false,
    clickbaitHooks = false
  ) => {
    const params = new URLSearchParams({ count: count.toString() });
    if (targetDuration) params.set("target_duration", targetDuration.toString());
    if (strictUnder1Min) params.set("strict_under_1min", "true");
    if (clickbaitHooks) params.set("clickbait_hooks", "true");
    return request<CandidateClip[]>(`/projects/${projectId}/clips/suggest?${params.toString()}`, {
      method: "POST",
    });
  },
  createCustomClip: (projectId: string, payload: { start: number; end: number; text: string; title?: string }) =>
    request<CandidateClip>(`/projects/${projectId}/clips/custom`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getClipThumbnailUrl: (projectId: string, clipId: string) =>
    `${API_BASE}/projects/${projectId}/clips/${clipId}/thumbnail`,
  getClipMetadata: (projectId: string, clipId: string) =>
    request<SocialMetadata>(`/projects/${projectId}/clips/${clipId}/metadata`, {
      method: "POST",
    }),

  // Live Crop Preview & Override
  getCropPreview: (projectId: string, clipId: string, platform = "tiktok", framingMode?: string) => {
    const params = new URLSearchParams({ platform });
    if (framingMode) params.set("framing_mode", framingMode);
    return request<CropPreviewResponse>(`/projects/${projectId}/clips/${clipId}/crop-preview?${params.toString()}`);
  },
  getCropDebugVideoUrl: (projectId: string, clipId: string, platform = "tiktok") =>
    `${API_BASE}/projects/${projectId}/clips/${clipId}/crop-debug-video?platform=${encodeURIComponent(platform)}`,
  saveCropOverride: (projectId: string, clipId: string, override: CropOverride) =>
    request<{ clip_id: string; override: CropOverride }>(`/projects/${projectId}/clips/${clipId}/crop-override`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(override),
    }),

  // Transcript Editor & Diarization & Translation
  getTranscript: (projectId: string) => request<TranscriptResponse>(`/projects/${projectId}/transcript`),
  updateTranscript: (projectId: string, segments: { id: number; text: string }[]) =>
    request<{ status: string; segments_count: number }>(`/projects/${projectId}/transcript`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segments }),
    }),
  diarizeProject: (projectId: string, maxSpeakers = 2) =>
    request<DiarizationResult>(`/projects/${projectId}/diarize?max_speakers=${maxSpeakers}`, {
      method: "POST",
    }),
  getTranslationStatus: () =>
    request<{ argos_installed: boolean; installed_pairs: string[]; llm_available: boolean; supported_languages: Record<string, { name: string }> }>("/translation/status"),
  translateClip: (projectId: string, clipId: string, targetLanguage: string, bilingual = false) =>
    request<{ clip_id: string; source_language: string; target_language: string; bilingual: boolean; engine: string; lines: { start: number; end: number; text: string }[]; srt: string }>(
      `/projects/${projectId}/clips/${clipId}/translate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_language: targetLanguage, bilingual }),
      }
    ),

  // Autopilot, Batch Render, A/B Variants, Cancel/Retry
  startAutopilot: (
    projectId: string,
    clips = 5,
    captionStyle = "default",
    visualEffect = "none",
    targetDuration?: number,
    editStyle?: EditStyle,
    extra: {
      platform?: string;
      burn_hook?: boolean;
      punch_in?: boolean;
      music_track?: string;
      speech_cleanup?: boolean;
      tighten_silence?: boolean;
      target_language?: string;
      bilingual?: boolean;
      split_two_speakers?: boolean;
      framing_mode?: string;
      preset_id?: string;
      caption_font_size?: number;
      strict_under_1min?: boolean;
      clickbait_hooks?: boolean;
      profile_id?: string;
      quality_level?: ExportQualityLevel;
      resolution_profile?: ExportResolutionProfile;
      fps_mode?: ExportFpsMode;
      video_codec?: ExportVideoCodec;
    } = {}
  ) => {
    const params = new URLSearchParams({
      clips: clips.toString(),
      captions: captionStyle === "none" ? "false" : "true",
      caption_style: captionStyle === "none" ? "default" : captionStyle,
      visual_effect: visualEffect,
    });
    if (targetDuration) params.set("target_duration", targetDuration.toString());
    if (editStyle) params.set("style", editStyle);
    if (extra.platform) params.set("platform", extra.platform);
    if (extra.burn_hook) params.set("burn_hook", "true");
    if (extra.punch_in) params.set("punch_in", "true");
    if (extra.music_track) params.set("music_track", extra.music_track);
    if (extra.speech_cleanup) params.set("speech_cleanup", "true");
    if (extra.tighten_silence) params.set("tighten_silence", "true");
    if (extra.target_language) params.set("target_language", extra.target_language);
    if (extra.bilingual) params.set("bilingual", "true");
    if (extra.split_two_speakers) params.set("split_two_speakers", "true");
    if (extra.framing_mode) params.set("framing_mode", extra.framing_mode);
    if (extra.preset_id) params.set("preset_id", extra.preset_id);
    if (extra.caption_font_size) params.set("caption_font_size", extra.caption_font_size.toString());
    if (extra.strict_under_1min) params.set("strict_under_1min", "true");
    if (extra.clickbait_hooks) params.set("clickbait_hooks", "true");
    if (extra.profile_id) params.set("profile_id", extra.profile_id);
    if (extra.quality_level) params.set("quality_level", extra.quality_level);
    if (extra.resolution_profile) params.set("resolution_profile", extra.resolution_profile);
    if (extra.fps_mode) params.set("fps_mode", extra.fps_mode);
    if (extra.video_codec) params.set("video_codec", extra.video_codec);
    return request<RenderJob>(`/projects/${projectId}/autopilot?${params.toString()}`, {
      method: "POST",
    });
  },
  batchRender: (
    projectId: string,
    payload: {
      clip_ids?: string[];
      platform?: string;
      caption_style?: string;
      visual_effect?: string;
      burn_captions?: boolean;
      punch_in?: boolean;
      tighten_silence?: boolean;
      target_duration?: number;
      style?: EditStyle;
      burn_hook?: boolean;
      hook_texts?: Record<string, string>;
      music_track?: string;
      speech_cleanup?: boolean;
      target_language?: string;
      bilingual?: boolean;
      split_two_speakers?: boolean;
      framing_mode?: string;
      preset_id?: string;
      caption_font_size?: number;
      strict_under_1min?: boolean;
      clickbait_hooks?: boolean;
      profile_id?: string;
      quality_level?: ExportQualityLevel;
      resolution_profile?: ExportResolutionProfile;
      fps_mode?: ExportFpsMode;
      video_codec?: ExportVideoCodec;
    }
  ) =>
    request<RenderJob>(`/projects/${projectId}/renders/batch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  startABVariants: (
    projectId: string,
    clipId: string,
    platform = "tiktok",
    variants?: { label: string; caption_style: string; visual_effect: string; style: string; hook_text?: string }[]
  ) =>
    request<RenderJob>(`/projects/${projectId}/clips/${clipId}/ab-variants`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ platform, variants }),
    }),
  markWinner: (
    projectId: string,
    clipId: string,
    payload: { variant_label: string; caption_style?: string; visual_effect?: string; style_preset?: string; platform?: string }
  ) =>
    request<{ status: string; analytics_id: string }>(`/projects/${projectId}/clips/${clipId}/winner`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getJobStatus: (jobId: string) => request<RenderJob>(`/renders/${jobId}`),
  getLatestJob: (projectId: string) => request<RenderJob | null>(`/projects/${projectId}/renders/latest`),
  getJobManifest: (jobId: string) => request<{ job_id: string; status: string; stage_message?: string; manifest: Record<string, unknown> }>(`/renders/${jobId}/manifest`),
  cancelJob: (jobId: string) => request<RenderJob>(`/renders/${jobId}/cancel`, { method: "POST" }),
  retryJob: (jobId: string) => request<RenderJob>(`/renders/${jobId}/retry`, { method: "POST" }),
  getDownloadUrl: (jobId: string, index = 0) => `${API_BASE}/renders/${jobId}/download?index=${index}`,
  getExportZipUrl: (jobId: string) => `${API_BASE}/renders/${jobId}/export-zip`,

  getFxPreview: (
    projectId: string,
    opts: { style?: EditStyle; seed?: number; clipIds?: string[] } = {}
  ) => {
    const params = new URLSearchParams();
    if (opts.style) params.set("style", opts.style);
    if (opts.seed !== undefined) params.set("seed", opts.seed.toString());
    if (opts.clipIds?.length) params.set("clip_ids", opts.clipIds.join(","));
    const qs = params.toString() ? `?${params.toString()}` : "";
    return request<FxPreview>(`/projects/${projectId}/renders/fx-preview${qs}`);
  },

  // Proxy Video
  createProxy: (projectId: string) => request<{ project_id: string; proxy_path: string }>(`/projects/${projectId}/proxy`, { method: "POST" }),
  getProxyUrl: (projectId: string) => `${API_BASE}/projects/${projectId}/proxy`,

  // System & Presets
  getProviderStatus: () => request<ProviderStatus>("/providers/status"),
  getDiagnostics: () => request<Record<string, unknown>>("/diagnostics"),
  getPresets: () => request<Record<string, StylePreset>>("/presets"),
  getPreset: (presetId: string) => request<StylePreset>(`/presets/${presetId}`),
  createPreset: (preset: Partial<StylePreset> & { id: string; name: string }) =>
    request<StylePreset>("/presets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(preset),
    }),
  deletePreset: (presetId: string) => request<void>(`/presets/${presetId}`, { method: "DELETE" }),

  // Analytics
  getAnalyticsSummary: () => request<AnalyticsSummary>("/analytics/summary"),
  listAnalytics: (projectId?: string) =>
    request<ClipAnalyticsItem[]>(projectId ? `/projects/${projectId}/analytics` : "/analytics"),
  logAnalytics: (payload: Partial<ClipAnalyticsItem> & { project_id: string; clip_id: string }) =>
    request<ClipAnalyticsItem>("/analytics", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteAnalytics: (id: string) => request<void>(`/analytics/${id}`, { method: "DELETE" }),

  getPlatformDimensions: () => ({
    tiktok: [1080, 1920],
    youtube_shorts: [1080, 1920],
    instagram_reels: [1080, 1920],
    instagram_post: [1080, 1080],
    instagram_story: [1080, 1920],
    linkedin: [1080, 1080],
    twitter: [1280, 720],
    youtube: [1920, 1080],
    square: [1080, 1080],
    landscape: [1920, 1080],
  }),

  // Effects Library, 15 Profiles, Beats, Keyframes & Exact Server Preview
  getEffectsLibrary: (opts: { category?: string; q?: string; profile?: string; ai_auto_only?: boolean } = {}) => {
    const p = new URLSearchParams();
    if (opts.category) p.set("category", opts.category);
    if (opts.q) p.set("q", opts.q);
    if (opts.profile) p.set("profile", opts.profile);
    if (opts.ai_auto_only) p.set("ai_auto_only", "true");
    const qs = p.toString() ? `?${p.toString()}` : "";
    return request<import("@/types").EffectDefinition[]>(`/effects${qs}`);
  },
  getEditingProfiles: () => request<import("@/types").ContentProfileSpec[]>("/profiles"),
  analyzeClipBeats: (projectId: string, clipId: string) =>
    request<import("@/types").AudioAnalysisResult>(`/projects/${projectId}/clips/${clipId}/beats`, {
      method: "POST",
    }),
  getClipEditPlan: (projectId: string, clipId: string, profileId?: string) => {
    const qs = profileId ? `?profile_id=${encodeURIComponent(profileId)}` : "";
    return request<{
      source: string;
      plan: import("@/types").ClipTimelinePlan;
      retention: import("@/types").RetentionDiagnostics;
    }>(`/projects/${projectId}/clips/${clipId}/edit-plan${qs}`);
  },
  saveClipEditPlan: (projectId: string, clipId: string, plan: import("@/types").ClipTimelinePlan) =>
    request<{ saved: boolean; plan: import("@/types").ClipTimelinePlan }>(
      `/projects/${projectId}/clips/${clipId}/edit-plan`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(plan),
      }
    ),
  aiSuggestClipEffects: (projectId: string, clipId: string, payload: { profile_id?: string; save?: boolean }) =>
    request<{
      saved: boolean;
      plan: import("@/types").ClipTimelinePlan;
      retention: import("@/types").RetentionDiagnostics;
    }>(`/projects/${projectId}/clips/${clipId}/ai-suggest-effects`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  renderClipExactPreview: (
    projectId: string,
    clipId: string,
    payload: {
      mode: "before" | "after";
      platform: string;
      caption_style: string;
      burn_captions: boolean;
      caption_font_size?: number;
      plan?: import("@/types").ClipTimelinePlan;
    }
  ) =>
    request<{ ready: boolean; mode: string; duration: number; video_url: string }>(
      `/projects/${projectId}/clips/${clipId}/preview-render`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),
  getClipExactPreviewUrl: (projectId: string, clipId: string, mode: "before" | "after" = "after") =>
    `${API_BASE}/projects/${projectId}/clips/${clipId}/preview-render?mode=${mode}`,

  // Creator Studio No. 2 — AI Narration, Voice Models & Trending Reels
  getStudio2Engines: () => request<import("@/types").Studio2EngineSpec[]>("/studio2/engines"),
  getStudio2Voices: () => request<import("@/types").NarratorVoiceSpec[]>("/studio2/voices"),
  previewStudio2Voice: async (
    voiceId: import("@/types").NarratorVoiceId,
    text?: string,
    speed = 1.06,
    signal?: AbortSignal,
    ttsProvider: import("@/types").TTSEngineChoice = "auto",
    onMeta?: (meta: { provider?: string; model?: string; timingKind?: string }) => void
  ): Promise<string> => {
    const params = new URLSearchParams({ speed: speed.toString(), tts_provider: ttsProvider });
    if (text) params.set("text", text);
    const res = await fetch(`${API_BASE}/studio2/voices/${voiceId}/preview?${params.toString()}`, {
      method: "POST",
      signal,
    });
    if (!res.ok) {
      throw new Error(`Voice preview failed (${res.status})`);
    }
    if (onMeta) {
      onMeta({
        provider: res.headers.get("X-Clippy-TTS-Provider") || undefined,
        model: res.headers.get("X-Clippy-TTS-Model") || undefined,
        timingKind: res.headers.get("X-Clippy-Timing-Kind") || undefined,
      });
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },
  getStudio2Plan: (projectId: string) =>
    request<{ available: boolean; plan: import("@/types").NarrationPlan | null }>(
      `/projects/${projectId}/studio2/plan`
    ),
  saveStudio2Plan: (projectId: string, plan: import("@/types").NarrationPlan) =>
    request<import("@/types").NarrationPlan>(`/projects/${projectId}/studio2/plan`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(plan),
    }),
  generateStudio2Script: (
    projectId: string,
    payload: {
      style: import("@/types").NarrationStyle;
      voice_id: import("@/types").NarratorVoiceId;
      target_duration_sec: number;
      voice_speed?: number;
    }
  ) =>
    request<import("@/types").NarrationPlan>(`/projects/${projectId}/studio2/generate-script`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  startStudio2Render: (
    projectId: string,
    payload: import("@/types").NarratedRenderConfigPayload
  ) =>
    request<RenderJob>(`/projects/${projectId}/studio2/render`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  // Face Trainer (Smart Annotation & Safe Non-Degrading Fine-Tuning)
  getFaceTrainerStatus: () =>
    request<import("@/types").FaceTrainerStatusResponse>("/face-trainer/status"),

  // Project-Level Privacy Consent for Cloud Visual Analysis
  getProjectVisualConsent: (projectId: string) =>
    request<import("@/types").ProjectVisualConsentInfo>(`/projects/${projectId}/visual-consent`),
  updateProjectVisualConsent: (
    projectId: string,
    payload: { approved: boolean; acknowledged_disclosure: boolean }
  ) =>
    request<import("@/types").ProjectVisualConsentInfo>(`/projects/${projectId}/visual-consent`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getFaceTrainerFrames: (projectId: string) =>
    request<import("@/types").FaceTrainerDataset>(`/face-trainer/projects/${projectId}/frames`),
  extractFaceTrainerFrames: (
    projectId: string,
    payload: { max_frames?: number; sampling_mode?: string; preserve_existing?: boolean } = {}
  ) =>
    request<import("@/types").FaceTrainerDataset>(`/face-trainer/projects/${projectId}/extract`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getFaceTrainerFrameImageUrl: (projectId: string, frameId: string) =>
    `${API_BASE}/face-trainer/projects/${projectId}/frames/${frameId}/image`,
  saveFaceTrainerAnnotations: (
    projectId: string,
    frameId: string,
    payload: { boxes: import("@/types").AnnotatedFaceBox[]; no_faces: boolean }
  ) =>
    request<import("@/types").FaceTrainerDataset>(
      `/face-trainer/projects/${projectId}/frames/${frameId}/annotations`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),
  deleteFaceTrainerFrame: (projectId: string, frameId: string) =>
    request<import("@/types").FaceTrainerDataset>(
      `/face-trainer/projects/${projectId}/frames/${frameId}`,
      { method: "DELETE" }
    ),
  compareFaceTrainerFrame: (projectId: string, frameId: string) =>
    request<import("@/types").FaceFrameCompareResponse>(
      `/face-trainer/projects/${projectId}/frames/${frameId}/compare`,
      { method: "POST" }
    ),
  trainFaceTrainerModel: (projectId?: string | null) =>
    request<import("@/types").FaceAdapterModel>("/face-trainer/train", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_id: projectId || null }),
    }),
  resetFaceTrainerModel: () =>
    request<{ status: string; adapter_active: boolean }>("/face-trainer/reset", {
      method: "POST",
    }),
};
