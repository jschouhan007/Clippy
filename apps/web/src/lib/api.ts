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
const DEFAULT_API_BASE = RAW_API_ORIGIN
  ? RAW_API_ORIGIN.endsWith("/api/v1")
    ? RAW_API_ORIGIN
    : `${RAW_API_ORIGIN}/api/v1`
  : "/api/v1";

const REMOTE_BACKEND_STORAGE_KEY = "clipcat.remote_backend.v1";

export interface RemoteBackendConfig {
  url: string;
  token: string;
}

export function normalizeRemoteOrigin(rawUrl: string): string {
  let clean = rawUrl.trim().replace(/\/+$/, "");
  if (clean.toLowerCase().endsWith("/api/v1")) {
    clean = clean.slice(0, -"/api/v1".length).replace(/\/+$/, "");
  }
  return clean;
}

export function getRemoteBackendConfig(): RemoteBackendConfig | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(REMOTE_BACKEND_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<RemoteBackendConfig>;
    const url = normalizeRemoteOrigin(String(parsed.url || ""));
    const token = String(parsed.token || "").trim();
    if (!url || !token) return null;
    return { url, token };
  } catch {
    return null;
  }
}

export function setRemoteBackendConfig(cfg: RemoteBackendConfig): RemoteBackendConfig | null {
  if (typeof window === "undefined") return null;
  const url = normalizeRemoteOrigin(cfg.url);
  const token = cfg.token.trim();
  if (!url || !token) {
    clearRemoteBackendConfig();
    return null;
  }
  const saved: RemoteBackendConfig = { url, token };
  window.localStorage.setItem(REMOTE_BACKEND_STORAGE_KEY, JSON.stringify(saved));
  window.dispatchEvent(new CustomEvent("clipcat:backend-changed", { detail: saved }));
  return saved;
}

export function clearRemoteBackendConfig(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(REMOTE_BACKEND_STORAGE_KEY);
  window.dispatchEvent(new CustomEvent("clipcat:backend-changed", { detail: null }));
}

export function getActiveApiBase(): string {
  const remote = getRemoteBackendConfig();
  if (remote) {
    return `${remote.url}/api/v1`;
  }
  return DEFAULT_API_BASE;
}

function normalizeEndpoint(endpoint: string): string {
  return endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
}

export function apiUrl(endpoint: string): string {
  return `${getActiveApiBase()}${normalizeEndpoint(endpoint)}`;
}

export function mediaUrl(endpoint: string): string {
  const base = apiUrl(endpoint);
  const remote = getRemoteBackendConfig();
  if (!remote?.token) return base;
  const sep = base.includes("?") ? "&" : "?";
  return `${base}${sep}token=${encodeURIComponent(remote.token)}`;
}

function tunnelBypassHeaders(originUrl: string): Record<string, string> {
  const lower = (originUrl || "").toLowerCase();
  const out: Record<string, string> = {};
  if (lower.includes("ngrok")) {
    out["ngrok-skip-browser-warning"] = "true";
  }
  if (lower.includes("pinggy")) {
    out["X-Pinggy-No-Screen"] = "true";
  }
  return out;
}

function getAuthHeaders(): Record<string, string> {
  const remote = getRemoteBackendConfig();
  if (!remote?.token) return {};
  return {
    Authorization: `Bearer ${remote.token}`,
    ...tunnelBypassHeaders(remote.url),
  };
}

export async function testRemoteBackend(cfg: RemoteBackendConfig): Promise<ProviderStatus> {
  const url = normalizeRemoteOrigin(cfg.url);
  const token = cfg.token.trim();
  if (!url || !token) {
    throw new Error("Both Colab Tunnel URL and Access Token are required.");
  }
  let res: Response;
  try {
    res = await fetch(`${url}/api/v1/providers/status`, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        ...tunnelBypassHeaders(url),
      },
    });
  } catch (err) {
    // Browser masks ERR_NGROK_3200 / missing CORS as generic "Failed to fetch"; ask our server probe for the real cause
    try {
      const checkRes = await fetch("/api/tunnel-check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, token }),
        cache: "no-store",
      });
      if (checkRes.ok) {
        const diag = (await checkRes.json()) as { reason?: string; ok?: boolean };
        if (diag.reason && !diag.ok) {
          throw new Error(diag.reason);
        }
      }
    } catch (diagErr) {
      if (diagErr instanceof Error && diagErr.message && !diagErr.message.includes("Failed to fetch")) {
        throw diagErr;
      }
    }
    throw err instanceof Error ? err : new Error("Could not reach GPU tunnel.");
  }
  if (!res.ok) {
    let detail = `Connection failed (${res.status})`;
    try {
      const json = (await res.json()) as { detail?: string };
      if (json.detail) detail = json.detail;
    } catch {
      // ignore non-json
    }
    throw new Error(detail);
  }
  return (await res.json()) as ProviderStatus;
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

async function throwIfNotOk(res: Response): Promise<void> {
  if (res.ok) return;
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

let unauthorizedSyncHandler: (() => Promise<boolean>) | null = null;
let inflightSyncHeal: Promise<boolean> | null = null;

export function setUnauthorizedSyncHandler(handler: (() => Promise<boolean>) | null): void {
  unauthorizedSyncHandler = handler;
}

async function tryHealUnauthorized(): Promise<boolean> {
  if (!unauthorizedSyncHandler) return false;
  if (inflightSyncHeal) return inflightSyncHeal;
  inflightSyncHeal = unauthorizedSyncHandler().finally(() => {
    inflightSyncHeal = null;
  });
  return inflightSyncHeal;
}

async function request<T>(endpoint: string, options?: RequestInit, _retried = false): Promise<T> {
  const url = apiUrl(endpoint);
  const res = await fetch(url, {
    ...options,
    headers: {
      Accept: "application/json",
      ...getAuthHeaders(),
      ...options?.headers,
    },
  });

  if (res.status === 401 && !_retried && getRemoteBackendConfig()) {
    const healed = await tryHealUnauthorized().catch(() => false);
    if (healed) {
      return request<T>(endpoint, options, true);
    }
  }

  await throwIfNotOk(res);
  if (res.status === 204) {
    return {} as T;
  }
  return res.json();
}

async function localRequest<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const url = `${DEFAULT_API_BASE}${normalizeEndpoint(endpoint)}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      Accept: "application/json",
      ...options?.headers,
    },
  });

  await throwIfNotOk(res);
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

  // Local PC Home-IP Relay (used when remote Colab IP hits YouTube bot checks)
  isLocalBackendReachable: async (): Promise<boolean> => {
    try {
      const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = ctrl ? window.setTimeout(() => ctrl.abort(), 2500) : null;
      try {
        const res = await fetch(`${DEFAULT_API_BASE}/health`, {
          method: "GET",
          signal: ctrl?.signal,
        });
        return res.ok;
      } finally {
        if (timer !== null) window.clearTimeout(timer);
      }
    } catch {
      return false;
    }
  },
  probeVideoUrlLocal: (url: string) =>
    localRequest<ProbedUrlInfo>("/projects/probe-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    }),
  createProjectFromUrlLocal: (payload: {
    url: string;
    name?: string;
    max_height?: number | null;
    trim_start?: number | null;
    trim_end?: number | null;
  }) =>
    localRequest<Project>("/projects/from-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getProjectLocal: (id: string) => localRequest<Project>(`/projects/${id}`),
  deleteProjectLocal: (id: string) => localRequest<void>(`/projects/${id}`, { method: "DELETE" }),
  fetchLocalSourceFile: async (projectId: string, preferredName = "video.mp4"): Promise<File> => {
    let res = await fetch(`${DEFAULT_API_BASE}/projects/${projectId}/source`);
    if (res.status === 404 || res.status === 405) {
      res = await fetch(`${DEFAULT_API_BASE}/projects/${projectId}/proxy`);
    }
    await throwIfNotOk(res);
    const blob = await res.blob();
    const safeName = preferredName.toLowerCase().endsWith(".mp4")
      ? preferredName
      : `${preferredName.replace(/[^a-zA-Z0-9._-]+/g, "_").slice(0, 60) || "video"}.mp4`;
    return new File([blob], safeName, { type: blob.type || "video/mp4" });
  },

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
      xhr.open("POST", apiUrl(`/projects/${projectId}/assets`));
      xhr.setRequestHeader("Accept", "application/json");
      const auth = getAuthHeaders();
      if (auth.Authorization) {
        xhr.setRequestHeader("Authorization", auth.Authorization);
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
    mediaUrl(`/projects/${projectId}/characters/${encodeURIComponent(characterId)}/thumbnail`),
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
  getLogoUrl: (projectId: string) => mediaUrl(`/projects/${projectId}/branding/logo`),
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
  getAudioTrackUrl: (trackId: string) => mediaUrl(`/audio/library/${trackId}`),

  // Clips & Suggestions
  getClips: (projectId: string) => request<CandidateClip[]>(`/projects/${projectId}/clips`),
  suggestClips: (
    projectId: string,
    count = 5,
    targetDuration?: number,
    strictUnder1Min = false,
    clickbaitHooks = false,
    sourceLanguage?: import("@/types").SourceSpeechLanguage,
    skipTranscription = false
  ) => {
    const params = new URLSearchParams({ count: count.toString() });
    if (targetDuration) params.set("target_duration", targetDuration.toString());
    if (strictUnder1Min) params.set("strict_under_1min", "true");
    if (clickbaitHooks) params.set("clickbait_hooks", "true");
    if (sourceLanguage) params.set("source_language", sourceLanguage);
    if (skipTranscription) params.set("skip_transcription", "true");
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
    mediaUrl(`/projects/${projectId}/clips/${clipId}/thumbnail`),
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
    mediaUrl(`/projects/${projectId}/clips/${clipId}/crop-debug-video?platform=${encodeURIComponent(platform)}`),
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
      source_language?: import("@/types").SourceSpeechLanguage;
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
      skip_transcription?: boolean;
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
    if (extra.source_language) params.set("source_language", extra.source_language);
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
    if (extra.skip_transcription || captionStyle === "none") params.set("skip_transcription", "true");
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
      source_language?: import("@/types").SourceSpeechLanguage;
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
      skip_transcription?: boolean;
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
  getDownloadUrl: (jobId: string, index = 0) => mediaUrl(`/renders/${jobId}/download?index=${index}`),
  getExportZipUrl: (jobId: string) => mediaUrl(`/renders/${jobId}/export-zip`),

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
  getProxyUrl: (projectId: string) => mediaUrl(`/projects/${projectId}/proxy`),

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
    mediaUrl(`/projects/${projectId}/clips/${clipId}/preview-render?mode=${mode}`),

  // Creator Studio No. 2 — AI Narration, Voice Models & Trending Reels
  getStudio2Engines: () => request<import("@/types").Studio2EngineSpec[]>("/studio2/engines"),
  getStudio2Voices: () => request<import("@/types").NarratorVoiceSpec[]>("/studio2/voices"),
  previewStudio2Voice: async (
    voiceId: import("@/types").NarratorVoiceId,
    text?: string,
    speed = 1.06,
    signal?: AbortSignal,
    ttsProvider: import("@/types").TTSEngineChoice = "auto",
    onMeta?: (meta: { provider?: string; model?: string; timingKind?: string }) => void,
    language: import("@/types").SupportedLanguage = "en"
  ): Promise<string> => {
    const params = new URLSearchParams({
      speed: speed.toString(),
      tts_provider: ttsProvider,
      language,
    });
    if (text) params.set("text", text);
    const res = await fetch(apiUrl(`/studio2/voices/${voiceId}/preview?${params.toString()}`), {
      method: "POST",
      headers: { ...getAuthHeaders() },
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
      language?: import("@/types").SupportedLanguage;
      voice_id: import("@/types").NarratorVoiceId;
      target_duration_sec: number;
      voice_speed?: number;
      skip_transcription?: boolean;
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
    mediaUrl(`/face-trainer/projects/${projectId}/frames/${frameId}/image`),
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

  // Studio 3: Manhwa Story Studio
  getStudio3Config: () =>
    request<import("@/types").Studio3Capabilities>("/studio3/config"),
  listStudio3Jobs: () =>
    request<import("@/types").Studio3Job[]>("/studio3/jobs"),
  createStudio3Job: (payload: {
    name?: string;
    source_url?: string | null;
    start_fetch?: boolean;
    previous_job_id?: string | null;
    settings?: Partial<import("@/types").Studio3Settings>;
    source_attribution?: Partial<import("@/types").Studio3SourceAttribution>;
  }) =>
    request<import("@/types").Studio3Job>("/studio3/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getStudio3Job: (jobId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}`),
  fetchStudio3Chapter: (
    jobId: string,
    source_url: string,
    scraper_profile?: "auto" | "aggressive_scroll" | "conservative"
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/fetch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_url, ...(scraper_profile ? { scraper_profile } : {}) }),
    }),
  uploadStudio3Files: async (jobId: string, files: File[], replace = true) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f, (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name));
    form.append("replace", replace ? "true" : "false");
    const res = await fetch(apiUrl(`/studio3/jobs/${jobId}/upload`), {
      method: "POST",
      headers: { ...getAuthHeaders() },
      body: form,
    });
    if (!res.ok) {
      let detail = `Upload failed (${res.status})`;
      try {
        const j = (await res.json()) as { detail?: string };
        if (j.detail) detail = j.detail;
      } catch {
        // keep status text
      }
      throw new Error(detail);
    }
    return (await res.json()) as import("@/types").Studio3Job;
  },
  patchStudio3Panels: (
    jobId: string,
    payload: {
      ordered_ids?: string[];
      updates?: { id: string; kept?: boolean; is_hero?: boolean }[];
      source_attribution?: import("@/types").Studio3SourceAttribution;
      settings?: import("@/types").Studio3Settings;
    }
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  cancelStudio3Job: (jobId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/cancel`, {
      method: "POST",
    }),
  deleteStudio3Job: (jobId: string) =>
    request<void>(`/studio3/jobs/${jobId}`, {
      method: "DELETE",
    }),
  getStudio3PanelImageUrl: (
    jobId: string,
    panelId: string,
    variant: "original" | "cleaned" = "original",
    width = 0,
    versionTag = ""
  ) => {
    const qs = new URLSearchParams({ variant });
    if (width > 0) qs.set("w", String(width));
    if (versionTag) qs.set("v", versionTag);
    return mediaUrl(`/studio3/jobs/${jobId}/panels/${panelId}/image?${qs.toString()}`);
  },
  processStudio3Panels: (jobId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/process-panels`, {
      method: "POST",
    }),
  cropStudio3Panel: (
    jobId: string,
    panelId: string,
    payload: { x: number; y: number; width: number; height: number }
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/${panelId}/crop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  splitStudio3Panel: (jobId: string, panelId: string, split_ratio: number) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/${panelId}/split`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ split_ratio }),
    }),
  mergeStudio3Panels: (jobId: string, panel_ids: string[]) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/merge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ panel_ids }),
    }),
  autoFrameStudio3Panels: (
    jobId: string,
    payload: { aspect_ratio?: import("@/types").Studio3AspectRatio; stack_short_panels?: boolean } = {}
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/auto-frame`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  deleteStudio3Panel: (jobId: string, panelId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/${panelId}`, {
      method: "DELETE",
    }),
  restoreStudio3Panel: (jobId: string, panelId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/panels/${panelId}/restore`, {
      method: "POST",
    }),
  purgeStudio3Trash: (jobId: string, panelId?: string) => {
    const qs = panelId ? `?panel_id=${encodeURIComponent(panelId)}` : "";
    return request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/trash${qs}`, {
      method: "DELETE",
    });
  },
  analyzeStudio3Chapter: (jobId: string, forceReslice = false) =>
    request<import("@/types").Studio3Job>(
      `/studio3/jobs/${jobId}/analyze?force_reslice=${forceReslice ? "true" : "false"}`,
      { method: "POST" }
    ),
  getStudio3Story: (jobId: string) =>
    request<import("@/types").Studio3StoryResponse>(`/studio3/jobs/${jobId}/story`),
  saveStudio3Story: (
    jobId: string,
    payload: {
      analysis?: import("@/types").Studio3AnalysisDocument | null;
      story?: import("@/types").Studio3StorySummary | null;
    }
  ) =>
    request<import("@/types").Studio3StoryResponse>(`/studio3/jobs/${jobId}/story`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getStudio3Voices: (language: import("@/types").Studio3Language = "en") =>
    request<{
      language: import("@/types").Studio3Language;
      voices: import("@/types").Studio3VoiceSpec[];
      engines: import("@/types").Studio2EngineSpec[];
    }>(`/studio3/voices?language=${encodeURIComponent(language)}`),

  previewStudio3Voice: async (
    voiceId: string,
    payload: {
      text?: string;
      language?: import("@/types").Studio3Language;
      speed?: number;
      pitch_semitones?: number;
      emotion?: string;
      tts_provider?: string;
    }
  ): Promise<Blob> => {
    const res = await fetch(apiUrl(`/studio3/voices/${encodeURIComponent(voiceId)}/preview`), {
      method: "POST",
      headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const msg = await res.text().catch(() => "Voice preview failed");
      throw new Error(msg || `HTTP ${res.status}`);
    }
    return res.blob();
  },

  getStudio3Script: (jobId: string) =>
    request<{ script: import("@/types").Studio3NarrationScript | null }>(`/studio3/jobs/${jobId}/script`),

  saveStudio3Script: (jobId: string, script: import("@/types").Studio3NarrationScript) =>
    request<{ script: import("@/types").Studio3NarrationScript }>(`/studio3/jobs/${jobId}/script`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(script),
    }),

  generateStudio3Script: (
    jobId: string,
    payload: {
      preset?: import("@/types").Studio3PresetId;
      target_duration_sec?: number;
      language?: import("@/types").Studio3Language;
      custom_instruction?: string;
      loop_ending?: boolean;
      part_index?: number;
      total_parts?: number;
    }
  ) =>
    request<{
      script: import("@/types").Studio3NarrationScript;
      job: import("@/types").Studio3Job | null;
    }>(`/studio3/jobs/${jobId}/script/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  regenerateStudio3Line: (jobId: string, lineId: string, instruction = "") =>
    request<{ script: import("@/types").Studio3NarrationScript }>(
      `/studio3/jobs/${jobId}/script/lines/${encodeURIComponent(lineId)}/regenerate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction }),
      }
    ),

  synthesizeStudio3Voice: (
    jobId: string,
    payload: {
      voice_id?: string;
      voice_engine?: string;
      voice_speed?: number;
      voice_pitch_semitones?: number;
      voice_mode?: "single_narrator" | "multi_character";
      character_voices?: Record<string, string>;
      pronunciation_dict?: Record<string, string>;
      line_ids?: string[] | null;
      skip_word_align?: boolean;
    }
  ) =>
    request<{
      status: string;
      script: import("@/types").Studio3NarrationScript | null;
      job: import("@/types").Studio3Job | null;
    }>(`/studio3/jobs/${jobId}/voice/synthesize`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getStudio3AudioUrl: (jobId: string, filenameOrPath: string, version = "") => {
    const clean = filenameOrPath.split(/[\\/]/).pop() || filenameOrPath;
    const qs = version ? `?v=${encodeURIComponent(version)}` : "";
    return mediaUrl(`/studio3/jobs/${jobId}/audio/${encodeURIComponent(clean)}${qs}`);
  },

  getStudio3PresetPacks: () =>
    request<{
      packs: import("@/types").Studio3PresetPack[];
      music_tracks: { id: string; name: string; mood: string; bpm: number; duration_seconds: number; description: string }[];
      color_looks: string[];
      sfx_names: string[];
    }>("/studio3/preset-packs"),

  saveStudio3PresetPack: (pack: import("@/types").Studio3PresetPack) =>
    request<{ pack: import("@/types").Studio3PresetPack }>("/studio3/preset-packs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pack),
    }),

  getStudio3Timeline: (jobId: string) =>
    request<{
      timeline: import("@/types").Studio3TimelineEdit | null;
      retention_warnings: import("@/types").Studio3RetentionWarning[];
    }>(`/studio3/jobs/${jobId}/timeline`),

  saveStudio3Timeline: (jobId: string, timeline: import("@/types").Studio3TimelineEdit) =>
    request<{
      timeline: import("@/types").Studio3TimelineEdit;
      retention_warnings: import("@/types").Studio3RetentionWarning[];
    }>(`/studio3/jobs/${jobId}/timeline`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(timeline),
    }),

  buildStudio3Timeline: (
    jobId: string,
    payload: {
      preset_pack_id?: string;
      aspect_ratio?: import("@/types").Studio3AspectRatio;
      fps?: number;
      color_look?: string;
      music_track?: string;
      sfx_enabled?: boolean;
      beat_sync?: boolean;
      parallax_25d?: boolean;
      end_card_text?: string;
      caption_config?: import("@/types").Studio3CaptionRenderConfig;
    }
  ) =>
    request<{
      timeline: import("@/types").Studio3TimelineEdit;
      retention_warnings: import("@/types").Studio3RetentionWarning[];
      job: import("@/types").Studio3Job | null;
    }>(`/studio3/jobs/${jobId}/timeline/build`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  uploadStudio3CustomMusic: async (jobId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(apiUrl(`/studio3/jobs/${jobId}/music/upload`), {
      method: "POST",
      headers: { ...getAuthHeaders() },
      body: form,
    });
    if (!res.ok) throw new Error(`Upload failed (${res.status})`);
    return (await res.json()) as { path: string; license_source: string };
  },

  renderStudio3Video: (
    jobId: string,
    payload: {
      preview_mode?: boolean;
      preset_pack_id?: string;
      aspect_ratio?: import("@/types").Studio3AspectRatio;
      fps?: number;
      color_look?: string;
      parallax_25d?: boolean;
      end_card_text?: string;
      attribution_confirmed?: boolean;
      hook_variant_indices?: number[];
      generate_cover?: boolean;
      generate_post_pack?: boolean;
      burn_captions?: boolean;
    }
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/render`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getStudio3OutputUrl: (jobId: string, filenameOrPath: string, version = "") => {
    const clean = filenameOrPath.split(/[\\/]/).pop() || filenameOrPath;
    const qs = version ? `?v=${encodeURIComponent(version)}` : "";
    return mediaUrl(`/studio3/jobs/${jobId}/output/${encodeURIComponent(clean)}${qs}`);
  },

  generateStudio3Cover: (
    jobId: string,
    payload: { panel_id?: string | null; title_text?: string; subtitle_text?: string }
  ) =>
    request<{ cover_path: string; filename: string }>(`/studio3/jobs/${jobId}/cover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  generateStudio3PostPack: (jobId: string) =>
    request<{ post_pack: import("@/types").Studio3PostPack; post_txt_path: string }>(
      `/studio3/jobs/${jobId}/post-pack`,
      { method: "POST" }
    ),

  getStudio3SeriesContinuity: (jobId: string) =>
    request<{
      series_slug: string;
      suggested_part_number: number;
      total_episodes: number;
      previously_on_line: string;
      consistent_voice_id: string;
      consistent_preset_pack: string;
    }>(`/studio3/jobs/${jobId}/series-continuity`),

  getStudio3ChapterSplits: (jobId: string) =>
    request<{
      parts: {
        part_index: number;
        total_parts?: number;
        panel_count?: number;
        panel_ids: string[];
        cliffhanger_panel: string;
      }[];
    }>(`/studio3/jobs/${jobId}/chapter-splits`),

  duplicateStudio3Job: (jobId: string) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/duplicate`, {
      method: "POST",
    }),

  getStudio3BatchQueue: () =>
    request<{ items: import("@/types").Studio3BatchQueueItem[] }>("/studio3/batch"),

  enqueueStudio3Batch: (payload: {
    urls: string[];
    preset?: import("@/types").Studio3PresetId;
    preset_pack_id?: string;
    language?: import("@/types").Studio3Language;
    target_duration_sec?: number;
    auto_render?: boolean;
  }) =>
    request<{ items: import("@/types").Studio3BatchQueueItem[] }>("/studio3/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getStudio3PerformanceLog: () =>
    request<{
      entries: import("@/types").Studio3PerformanceEntry[];
      by_preset: { preset: string; videos: number; avg_views: number; avg_retention_pct: number }[];
      by_pack: { preset_pack_id: string; videos: number; avg_views: number; avg_retention_pct: number }[];
    }>("/studio3/performance"),

  addStudio3PerformanceEntry: (payload: {
    job_id: string;
    title: string;
    preset: import("@/types").Studio3PresetId;
    preset_pack_id: string;
    hook_text: string;
    views: number;
    avg_watch_sec: number;
    retention_pct: number;
    likes: number;
    notes?: string;
  }) =>
    request<{
      entries: import("@/types").Studio3PerformanceEntry[];
      by_preset: { preset: string; videos: number; avg_views: number; avg_retention_pct: number }[];
      by_pack: { preset_pack_id: string; videos: number; avg_views: number; avg_retention_pct: number }[];
    }>("/studio3/performance", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  // Manual Panel Picker + Synced Narration Reel Endpoints
  getStudio3PickerPanels: (jobId: string) =>
    request<import("@/types").PickerPanelsResponse>(`/studio3/jobs/${jobId}/panels`),

  triggerStudio3BackgroundOcr: (jobId: string, force = false, includeSfx = false) =>
    request<{ started: boolean; panel_count: number }>(
      `/studio3/jobs/${jobId}/ocr/run?force=${force ? "true" : "false"}&include_sfx=${includeSfx ? "true" : "false"}`,
      { method: "POST" }
    ),

  patchStudio3PickerPanel: (
    jobId: string,
    panelId: string,
    payload: { ocr_text?: string; ignored?: boolean }
  ) =>
    request<{ panel: import("@/types").Studio3PanelRecord }>(
      `/studio3/jobs/${jobId}/panels/${panelId}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  saveStudio3PickerSelection: (
    jobId: string,
    payload: Partial<{
      tone: import("@/types").Studio3PresetId;
      language: import("@/types").Studio3Language;
      words_per_panel: number;
      allow_spoilers: boolean;
      include_sfx_ocr: boolean;
      character_names: string;
      custom_instruction: string;
      voice_id: string;
      enable_voice: boolean;
      voice_engine: string;
      voice_speed: number;
      voice_pitch_semitones: number;
      pronunciation_dict: Record<string, string>;
      outro_text: string;
      burn_captions: boolean;
      caption_style: import("@/types").Studio3CaptionStyleMode;
      caption_font_name: string;
      caption_font_size: number | null;
      caption_position: "bottom_safe" | "middle" | "top_safe";
      music_track: string;
      color_look: string;
      enable_sfx: boolean;
      speed_lines: boolean;
      hook_text: string;
      auto_scroll_next: boolean;
      items: import("@/types").PickerSelectionItem[];
    }>
  ) =>
    request<{
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  patchStudio3PickerSelectionItem: (
    jobId: string,
    panelId: string,
    payload: Partial<{
      fit_mode: import("@/types").PickerFitMode;
      effect: import("@/types").PickerEffectMode;
      transition_in: import("@/types").Studio3TransitionEffect;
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
  ) =>
    request<{
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection/${panelId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  generateStudio3PickerNarration: (
    jobId: string,
    payload: {
      tone?: import("@/types").Studio3PresetId;
      language?: import("@/types").Studio3Language;
      words_per_panel?: number;
      allow_spoilers?: boolean;
      include_sfx_ocr?: boolean;
      character_names?: string;
      custom_instruction?: string;
      target_panel_id?: string | null;
      line_instruction?: string | null;
    }
  ) =>
    request<{
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection/narration`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  synthesizeStudio3PickerTts: (
    jobId: string,
    payload: {
      voice_id?: string;
      voice_engine?: string;
      voice_speed?: number;
      voice_pitch_semitones?: number;
      skip_word_align?: boolean;
    }
  ) =>
    request<{
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection/tts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  previewStudio3PickerReel: (
    jobId: string,
    payload: {
      enable_voice?: boolean;
      burn_captions?: boolean;
      caption_style?: import("@/types").Studio3CaptionStyleMode;
      caption_font_name?: string;
      caption_font_size?: number | null;
      caption_position?: "bottom_safe" | "middle" | "top_safe";
      music_track?: string;
      color_look?: string;
      enable_sfx?: boolean;
      speed_lines?: boolean;
      hook_text?: string;
      watermark_text?: string;
      progress_bar?: boolean;
    }
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/selection/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, preview_mode: true }),
    }),

  renderStudio3PickerReel: (
    jobId: string,
    payload: {
      enable_voice?: boolean;
      burn_captions?: boolean;
      caption_style?: import("@/types").Studio3CaptionStyleMode;
      caption_font_name?: string;
      caption_font_size?: number | null;
      caption_position?: "bottom_safe" | "middle" | "top_safe";
      music_track?: string;
      color_look?: string;
      enable_sfx?: boolean;
      speed_lines?: boolean;
      hook_text?: string;
      watermark_text?: string;
      progress_bar?: boolean;
    }
  ) =>
    request<import("@/types").Studio3Job>(`/studio3/jobs/${jobId}/selection/render`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, preview_mode: false }),
    }),

  getStudio3StripManifest: (jobId: string) =>
    request<import("@/types").StripManifest>(`/studio3/jobs/${jobId}/strip`),

  rebuildStudio3Strip: (jobId: string) =>
    request<import("@/types").StripManifest>(`/studio3/jobs/${jobId}/strip/build`, {
      method: "POST",
    }),

  getStudio3StripTileUrl: (jobId: string, filename: string, version = "") => {
    const clean = filename.split(/[\\/]/).pop() || filename;
    const qs = version ? `?v=${encodeURIComponent(version)}` : "";
    return mediaUrl(`/studio3/jobs/${jobId}/strip/tiles/${encodeURIComponent(clean)}${qs}`);
  },

  captureStudio3StripViewport: (jobId: string, yStart: number, yEnd: number) =>
    request<{
      captured_panel: import("@/types").Studio3PanelRecord;
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/strip/capture`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ y_start: Math.round(yStart), y_end: Math.round(yEnd) }),
    }),

  captureStudio3FreeSlices: (
    jobId: string,
    slices: { panel_id: string; y0_ratio: number; y1_ratio: number }[]
  ) =>
    request<{
      captured_panel: import("@/types").Studio3PanelRecord;
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection/capture-slices`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slices }),
    }),

  snapStudio3StripViewport: (jobId: string, yStart: number, yEnd: number, searchRadius = 140) =>
    request<{
      y_start: number;
      y_end: number;
      snapped_top: boolean;
      snapped_bottom: boolean;
    }>(`/studio3/jobs/${jobId}/strip/snap`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        y_start: Math.round(yStart),
        y_end: Math.round(yEnd),
        search_radius: Math.round(searchRadius),
      }),
    }),

  autoPickStudio3StripPanels: (
    jobId: string,
    payload: {
      target_count: number;
      replace_existing: boolean;
      avoid_repeats: boolean;
      use_vision_rerank: boolean;
      auto_randomize_fx: boolean;
      auto_generate_cover?: boolean;
      custom_prompt?: string;
      focus: "balanced" | "characters" | "action" | "artwork";
    }
  ) =>
    request<{
      captured_panels: import("@/types").Studio3PanelRecord[];
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
      summary: {
        picked_count: number;
        scanned_windows: number;
        qualified_windows: number;
        vision_rerank_used: boolean;
        cover_path?: string | null;
        focus: string;
        avoid_repeats: boolean;
        picks: {
          panel_id: string;
          y_start: number;
          y_end: number;
          score: number;
          reason: string;
          runner_ups?: { y_start: number; y_end: number; score: number; reason: string }[];
        }[];
      };
    }>(`/studio3/jobs/${jobId}/strip/auto-pick`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  swapStudio3StripPanel: (jobId: string, panelId: string, yStart: number, yEnd: number) =>
    request<{
      captured_panel: import("@/types").Studio3PanelRecord;
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/strip/swap-panel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        panel_id: panelId,
        y_start: Math.round(yStart),
        y_end: Math.round(yEnd),
      }),
    }),

  autoCastStudio3Voices: (jobId: string) =>
    request<{
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
      assignments: Record<string, string>;
    }>(`/studio3/jobs/${jobId}/selection/auto-cast`, {
      method: "POST",
    }),

  fetchStudio3StripCropPreviewBlob: async (
    jobId: string,
    yStart: number,
    yEnd: number,
    width = 220
  ): Promise<string> => {
    const res = await fetch(apiUrl(`/studio3/jobs/${jobId}/strip/preview-crop`), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify({
        y_start: Math.round(yStart),
        y_end: Math.round(yEnd),
        width: Math.round(width),
      }),
    });
    if (!res.ok) throw new Error(`Preview failed (${res.status})`);
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  bulkPatchStudio3SelectionItems: (
    jobId: string,
    payload: {
      panel_ids: string[];
      fit_mode?: import("@/types").PickerFitMode;
      effect?: import("@/types").PickerEffectMode;
      transition_in?: import("@/types").Studio3TransitionEffect;
      min_duration_s?: number;
      is_silent?: boolean;
      voice_override?: string;
      emotion?: string;
      voice_direction?: string;
    }
  ) =>
    request<{
      updated_count: number;
      selection: import("@/types").PickerSelectionDocument;
      estimated_duration_s: number;
      slots: { start_s: number; duration_s: number }[];
    }>(`/studio3/jobs/${jobId}/selection/bulk-patch`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getSystemCacheStats: () =>
    request<{
      temp_bytes: number;
      temp_files: number;
      picker_prep_bytes: number;
      picker_prep_files: number;
      cache_bytes: number;
      cache_files: number;
    }>("/system/cache-stats"),

  cleanupSystemCache: () =>
    request<{ freed_bytes: number; removed_files: number }>("/system/cache-cleanup", {
      method: "POST",
    }),
};
