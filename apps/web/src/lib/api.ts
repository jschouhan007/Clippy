import {
  AnalyticsSummary,
  CandidateClip,
  ClipAnalyticsItem,
  CropOverride,
  CropPreviewResponse,
  DiarizationResult,
  EditStyle,
  FxPreview,
  MusicTrack,
  Project,
  ProjectBranding,
  ProviderStatus,
  PublishRecord,
  RenderJob,
  SceneBoundary,
  SocialMetadata,
  StylePreset,
  TranscriptResponse,
} from "@/types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api/v1";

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
    try {
      const errorJson = await res.json();
      if (errorJson.detail) {
        errorMsg = typeof errorJson.detail === "string" ? errorJson.detail : JSON.stringify(errorJson.detail);
      }
    } catch {
      // ignore
    }
    throw new Error(errorMsg);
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
    `${API_BASE}/projects/${projectId}/clips/${clipId}/thumbnail`,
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
};
