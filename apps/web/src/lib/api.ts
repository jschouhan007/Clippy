import {
  AdminOverview,
  AdminRenderItem,
  AdminUserRow,
  AnalyticsSummary,
  AuthUser,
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
  LandingClip,
  MusicTrack,
  PickFaceResponse,
  Project,
  ProjectBranding,
  PromoCodeItem,
  ProviderStatus,
  PublicLandingData,
  PublishRecord,
  RenderJob,
  SceneBoundary,
  SiteSettings,
  SocialMetadata,
  StylePreset,
  SubscriptionPlan,
  TranscriptResponse,
  UserEntitlement,
} from "@/types";

const RAW_API_ORIGIN = (process.env.NEXT_PUBLIC_API_BASE_URL || "").trim().replace(/\/+$/, "");
const CLOUD_API_BASE = RAW_API_ORIGIN
  ? RAW_API_ORIGIN.endsWith("/api/v1")
    ? RAW_API_ORIGIN
    : `${RAW_API_ORIGIN}/api/v1`
  : "/api/v1";

const RAW_LOCAL_ORIGIN = (process.env.NEXT_PUBLIC_LOCAL_API_URL || "http://127.0.0.1:8000")
  .trim()
  .replace(/\/+$/, "");
const LOCAL_API_BASE = RAW_LOCAL_ORIGIN.endsWith("/api/v1")
  ? RAW_LOCAL_ORIGIN
  : `${RAW_LOCAL_ORIGIN}/api/v1`;

export type ComputeTarget = "cloud" | "local";

const COMPUTE_TARGET_KEY = "clipcat_compute_target";

export function isHostedFrontend(): boolean {
  if (typeof window === "undefined") return false;
  const host = window.location.hostname.toLowerCase();
  return host !== "localhost" && host !== "127.0.0.1" && host !== "::1";
}

export function getComputeTarget(): ComputeTarget {
  if (typeof window === "undefined") return "cloud";
  if (!isHostedFrontend()) return "cloud";
  try {
    return window.localStorage.getItem(COMPUTE_TARGET_KEY) === "local" ? "local" : "cloud";
  } catch {
    return "cloud";
  }
}

export function setComputeTarget(target: ComputeTarget): void {
  if (typeof window === "undefined") return;
  try {
    if (target === "local" && isHostedFrontend()) {
      window.localStorage.setItem(COMPUTE_TARGET_KEY, "local");
    } else {
      window.localStorage.removeItem(COMPUTE_TARGET_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function getLocalApiBase(): string {
  return LOCAL_API_BASE;
}

export function getActiveApiBase(): string {
  return getComputeTarget() === "local" ? LOCAL_API_BASE : CLOUD_API_BASE;
}

export async function probeLocalBackend(timeoutMs = 2000): Promise<boolean> {
  if (typeof window === "undefined") return false;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${LOCAL_API_BASE}/health`, {
      method: "GET",
      signal: controller.signal,
    });
    return res.ok;
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function pingCloudHealth(): Promise<void> {
  if (typeof window === "undefined") return;
  try {
    await fetch(`${CLOUD_API_BASE}/health`, { method: "GET" });
  } catch {
    // ignore keep-alive ping failures
  }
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

const inMemorySessionTokens: Record<ComputeTarget, string | null> = {
  cloud: null,
  local: null,
};

function tokenStorageKey(target: ComputeTarget): string {
  return `clipcat_session_token_${target}`;
}

function getStoredSessionToken(target: ComputeTarget = getComputeTarget()): string | null {
  if (inMemorySessionTokens[target]) return inMemorySessionTokens[target];
  if (typeof window === "undefined") return null;
  try {
    const tok = window.sessionStorage.getItem(tokenStorageKey(target));
    if (tok) inMemorySessionTokens[target] = tok;
    return tok;
  } catch {
    return null;
  }
}

function setStoredSessionToken(
  token?: string | null,
  target: ComputeTarget = getComputeTarget()
): void {
  inMemorySessionTokens[target] = token || null;
  if (typeof window === "undefined") return;
  try {
    if (token) {
      window.sessionStorage.setItem(tokenStorageKey(target), token);
    } else {
      window.sessionStorage.removeItem(tokenStorageKey(target));
    }
  } catch {
    // ignore storage errors
  }
}

async function request<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const target = getComputeTarget();
  const url = `${getActiveApiBase()}${endpoint}`;
  const bearer = getStoredSessionToken(target);
  const res = await fetch(url, {
    ...options,
    credentials: "include",
    headers: {
      Accept: "application/json",
      ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}),
      ...options?.headers,
    },
  });

  if (res.status === 401 && bearer) {
    setStoredSessionToken(null, target);
  }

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
  createProjectFromUrl: (url: string, name?: string) =>
    request<Project>("/projects/from-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, name: name || undefined }),
    }),
  batchCreateProjectsFromUrls: (urls: string[]) =>
    request<Project[]>("/projects/batch-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    }),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: "DELETE" }),

  // Media Asset & Scenes
  uploadAsset: (
    projectId: string,
    file: File,
    onProgress?: (pct: number, loaded: number, total: number) => void
  ): Promise<Project> => {
    const formData = new FormData();
    formData.append("file", file);
    if (!onProgress || typeof XMLHttpRequest === "undefined") {
      return request<Project>(`/projects/${projectId}/assets`, {
        method: "POST",
        body: formData,
      });
    }
    return new Promise<Project>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${getActiveApiBase()}/projects/${projectId}/assets`);
      xhr.withCredentials = true;
      xhr.setRequestHeader("Accept", "application/json");
      const bearer = getStoredSessionToken();
      if (bearer) {
        xhr.setRequestHeader("Authorization", `Bearer ${bearer}`);
      }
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
    `${getActiveApiBase()}/projects/${projectId}/characters/${encodeURIComponent(characterId)}/thumbnail`,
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
  getLogoUrl: (projectId: string) => `${getActiveApiBase()}/projects/${projectId}/branding/logo`,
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
  getAudioTrackUrl: (trackId: string) => `${getActiveApiBase()}/audio/library/${trackId}`,

  // Clips & Suggestions
  getClips: (projectId: string) => request<CandidateClip[]>(`/projects/${projectId}/clips`),
  suggestClips: (projectId: string, count = 5, targetDuration?: number, strictUnder1Min = false) => {
    const params = new URLSearchParams({ count: count.toString() });
    if (targetDuration) params.set("target_duration", targetDuration.toString());
    if (strictUnder1Min) params.set("strict_under_1min", "true");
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
    `${getActiveApiBase()}/projects/${projectId}/clips/${clipId}/thumbnail`,
  getClipMetadata: (projectId: string, clipId: string, model?: string, provider?: string) => {
    const params = new URLSearchParams();
    if (model) params.set("model", model);
    if (provider) params.set("provider", provider);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return request<SocialMetadata>(`/projects/${projectId}/clips/${clipId}/metadata${qs}`, {
      method: "POST",
    });
  },
  askNemotron: async (clipText: string, prompt: string) => {
    const res = await fetch("/api/ai/nemotron", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clipText, prompt }),
    });
    if (!res.ok) {
      let msg = "Failed to consult AI Script Coach";
      try {
        const errJson = await res.json();
        if (errJson?.error) msg = String(errJson.error);
      } catch {
        // ignore parse failure
      }
      throw new Error(msg);
    }
    return res.json() as Promise<{ model: string; response: string; reasoningTokens: number }>;
  },

  // Live Crop Preview & Override
  getCropPreview: (projectId: string, clipId: string, platform = "tiktok", framingMode?: string) => {
    const params = new URLSearchParams({ platform });
    if (framingMode) params.set("framing_mode", framingMode);
    return request<CropPreviewResponse>(`/projects/${projectId}/clips/${clipId}/crop-preview?${params.toString()}`);
  },
  getCropDebugVideoUrl: (projectId: string, clipId: string, platform = "tiktok") =>
    `${getActiveApiBase()}/projects/${projectId}/clips/${clipId}/crop-debug-video?platform=${encodeURIComponent(platform)}`,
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
  getDownloadUrl: (jobId: string, index = 0) => `${getActiveApiBase()}/renders/${jobId}/download?index=${index}`,
  getExportZipUrl: (jobId: string) => `${getActiveApiBase()}/renders/${jobId}/export-zip`,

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
  getProxyUrl: (projectId: string) => `${getActiveApiBase()}/projects/${projectId}/proxy`,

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

  // Social Publishing
  getPublishAccounts: () =>
    request<Record<string, { connected: boolean; account_label: string; token_preview: string; ig_user_id: string }>>("/publishing/accounts"),
  savePublishAccount: (payload: { platform: string; account_label?: string; access_token: string; ig_user_id?: string }) =>
    request<{ platform: string; connected: boolean }>("/publishing/accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  disconnectPublishAccount: (platform: string) =>
    request<void>(`/publishing/accounts/${platform}`, { method: "DELETE" }),
  publishClip: (payload: {
    project_id: string;
    job_id: string;
    clip_index: number;
    clip_id?: string;
    platform: string;
    title: string;
    description?: string;
    tags?: string[];
    privacy_status?: string;
    public_video_url?: string;
  }) =>
    request<PublishRecord>("/publishing/upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getPublishHistory: (projectId?: string) =>
    request<PublishRecord[]>(projectId ? `/publishing/history?project_id=${projectId}` : "/publishing/history"),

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

  // Public Landing & Auth
  getPublicLanding: () => request<PublicLandingData>("/public/landing"),
  getMe: () =>
    request<{ authenticated: boolean; user: AuthUser | null; google_oauth_enabled: boolean }>("/auth/me"),
  register: async (payload: { email: string; password: string; full_name?: string }) => {
    const res = await request<{ authenticated: boolean; user: AuthUser; session_token?: string }>("/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.session_token) setStoredSessionToken(res.session_token);
    return res;
  },
  login: async (payload: { email: string; password: string }) => {
    const res = await request<{ authenticated: boolean; user: AuthUser; session_token?: string }>("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.session_token) setStoredSessionToken(res.session_token);
    return res;
  },
  logout: async () => {
    try {
      return await request<{ ok: boolean }>("/auth/logout", { method: "POST" });
    } finally {
      setStoredSessionToken(null);
    }
  },
  changePassword: async (payload: { current_password: string; new_password: string }) => {
    const res = await request<{ ok: boolean; session_token?: string }>("/auth/change-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.session_token) setStoredSessionToken(res.session_token);
    return res;
  },
  getGoogleAuthUrl: (next = "/studio") =>
    `${getActiveApiBase()}/auth/google/start?next=${encodeURIComponent(next)}`,

  // Billing & Subscriptions
  getPlans: () => request<SubscriptionPlan[]>("/billing/plans"),
  getMySubscription: () =>
    request<{ entitlement: UserEntitlement; stripe_enabled: boolean; payment_instructions: string }>(
      "/billing/my-subscription"
    ),
  startCheckout: (plan_id: string, notes = "") =>
    request<{ status: string; checkout_url?: string | null; message: string }>("/billing/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan_id, notes }),
    }),
  redeemPromoCode: (code: string) =>
    request<{ status: string; entitlement: UserEntitlement; message: string }>("/billing/redeem-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    }),

  // Admin Command Center
  adminGetOverview: () => request<AdminOverview>("/admin/overview"),
  adminListUsers: () => request<AdminUserRow[]>("/admin/users"),
  adminListAdminAccounts: () => request<import("@/types").AdminAccountItem[]>("/admin/admin-accounts"),
  adminAddAdminAccount: (payload: { email: string; notes?: string }) =>
    request<import("@/types").AdminAccountItem>("/admin/admin-accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminRemoveAdminAccount: (email: string) =>
    request<void>(`/admin/admin-accounts/${encodeURIComponent(email)}`, { method: "DELETE" }),
  adminUpdateUser: (userId: string, payload: { full_name?: string; is_active?: boolean; is_admin?: boolean; new_password?: string }) =>
    request<AdminUserRow>(`/admin/users/${userId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminManageSubscription: (
    userId: string,
    payload: { action: "activate" | "revoke"; plan_id?: string; duration_days?: number; notes?: string }
  ) =>
    request<AdminUserRow>(`/admin/users/${userId}/subscription`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminListPlans: () => request<SubscriptionPlan[]>("/admin/plans"),
  adminUpdatePlan: (planId: string, payload: Partial<SubscriptionPlan>) =>
    request<SubscriptionPlan>(`/admin/plans/${planId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminListPromoCodes: () => request<PromoCodeItem[]>("/admin/promo-codes"),
  adminCreatePromoCode: (payload: {
    plan_id: string;
    duration_days?: number;
    max_uses?: number;
    expires_days?: number;
    custom_code?: string;
  }) =>
    request<PromoCodeItem>("/admin/promo-codes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminDeletePromoCode: (codeId: string) =>
    request<void>(`/admin/promo-codes/${codeId}`, { method: "DELETE" }),
  adminGetSiteSettings: () => request<SiteSettings>("/admin/site-settings"),
  adminUpdateSiteSettings: (payload: Partial<SiteSettings>) =>
    request<SiteSettings>("/admin/site-settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminListRenders: () => request<AdminRenderItem[]>("/admin/renders"),
  adminListShowcase: () => request<LandingClip[]>("/admin/showcase"),
  adminAddShowcaseFromRender: (payload: {
    job_id: string;
    clip_index: number;
    title: string;
    description?: string;
    category?: string;
    views_label?: string;
    aspect_ratio?: string;
    is_featured?: boolean;
    is_published?: boolean;
    sort_order?: number;
  }) =>
    request<LandingClip>("/admin/showcase/from-render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminUploadShowcase: (formData: FormData) =>
    request<LandingClip>("/admin/showcase/upload", {
      method: "POST",
      body: formData,
    }),
  adminUpdateShowcase: (clipId: string, payload: Partial<LandingClip>) =>
    request<LandingClip>(`/admin/showcase/${clipId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  adminDeleteShowcase: (clipId: string) =>
    request<void>(`/admin/showcase/${clipId}`, { method: "DELETE" }),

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
    `${getActiveApiBase()}/projects/${projectId}/clips/${clipId}/preview-render?mode=${mode}`,
};
