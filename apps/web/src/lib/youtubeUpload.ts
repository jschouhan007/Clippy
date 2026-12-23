export const YOUTUBE_CLIENT_ID_STORAGE_KEY = "clipcat.youtube_client_id.v1";
const YOUTUBE_QUOTA_STORAGE_KEY = "clipcat.youtube_quota.v1";
const YOUTUBE_HISTORY_STORAGE_KEY = "clipcat.youtube_history.v1";
const YOUTUBE_DAILY_QUOTA_LIMIT = 10000;
const YOUTUBE_UPLOAD_UNIT_COST = 1600;
const YOUTUBE_THUMB_UNIT_COST = 50;
const YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload";
const GIS_SCRIPT_SRC = "https://accounts.google.com/gsi/client";

export interface YouTubeQuotaStatus {
  dayKey: string;
  unitsUsed: number;
  limit: number;
  remainingUnits: number;
  uploadsRemaining: number;
}

export interface YouTubeUploadHistoryItem {
  id: string;
  title: string;
  url: string;
  uploadedAt: string;
  publishAt?: string | null;
}

function pacificDayKey(): string {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/Los_Angeles",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export function getYouTubeQuotaStatus(): YouTubeQuotaStatus {
  const dayKey = pacificDayKey();
  let unitsUsed = 0;
  if (typeof window !== "undefined") {
    try {
      const raw = window.localStorage.getItem(YOUTUBE_QUOTA_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as { dayKey?: string; unitsUsed?: number };
        if (parsed.dayKey === dayKey && Number.isFinite(parsed.unitsUsed)) {
          unitsUsed = Math.max(0, Number(parsed.unitsUsed));
        }
      }
    } catch {
      unitsUsed = 0;
    }
  }
  const remainingUnits = Math.max(0, YOUTUBE_DAILY_QUOTA_LIMIT - unitsUsed);
  return {
    dayKey,
    unitsUsed,
    limit: YOUTUBE_DAILY_QUOTA_LIMIT,
    remainingUnits,
    uploadsRemaining: Math.floor(remainingUnits / YOUTUBE_UPLOAD_UNIT_COST),
  };
}

export function recordYouTubeQuotaUnits(units: number): YouTubeQuotaStatus {
  const cur = getYouTubeQuotaStatus();
  const next = cur.unitsUsed + Math.max(0, units);
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(
        YOUTUBE_QUOTA_STORAGE_KEY,
        JSON.stringify({ dayKey: cur.dayKey, unitsUsed: next })
      );
      window.dispatchEvent(new CustomEvent("clipcat:youtube-history-changed"));
    } catch {
      // Ignore storage error
    }
  }
  return getYouTubeQuotaStatus();
}

export function getYouTubeUploadHistory(): YouTubeUploadHistoryItem[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(YOUTUBE_HISTORY_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as YouTubeUploadHistoryItem[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function recordYouTubeUploadHistory(item: YouTubeUploadHistoryItem): void {
  if (typeof window === "undefined") return;
  try {
    const list = getYouTubeUploadHistory().filter((x) => x.id !== item.id);
    list.unshift(item);
    window.localStorage.setItem(YOUTUBE_HISTORY_STORAGE_KEY, JSON.stringify(list.slice(0, 100)));
    window.dispatchEvent(new CustomEvent("clipcat:youtube-history-changed"));
  } catch {
    // Ignore storage error
  }
}

export function checkYouTubeMetadataWarnings(params: {
  title: string;
  description: string;
}): string[] {
  const warnings: string[] = [];
  const t = params.title.trim();
  if (!t) warnings.push("Title is empty.");
  if (t.length > 95) warnings.push("Title is close to the 100-character YouTube limit.");
  if (!/#shorts\b/i.test(t) && !/#shorts\b/i.test(params.description)) {
    warnings.push("Neither title nor description contains #Shorts.");
  }
  const normalized = t.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  if (normalized) {
    const dup = getYouTubeUploadHistory().find(
      (h) => h.title.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim() === normalized
    );
    if (dup) {
      warnings.push(`Duplicate title detected (already uploaded on ${dup.uploadedAt.slice(0, 10)}).`);
    }
  }
  return warnings;
}

/**
 * Compute next staggered datetime-local value based on the latest scheduled upload.
 */
export function getNextStaggeredScheduleLocal(hoursStep: number): string {
  const history = getYouTubeUploadHistory();
  let baseMs = Date.now();
  for (const h of history) {
    if (h.publishAt) {
      const ms = new Date(h.publishAt).getTime();
      if (!Number.isNaN(ms) && ms > baseMs) baseMs = ms;
    }
  }
  const target = new Date(baseMs + Math.max(1, hoursStep) * 3600 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(
    target.getHours()
  )}:${pad(target.getMinutes())}`;
}

export function generateShortsHookIdeas(params: {
  title: string;
  description: string;
}): {
  titles: string[];
  pinnedComment: string;
  hashtags: string[];
} {
  const rawBase = params.title.replace(/#shorts\b/gi, "").trim() || "This Scene";
  const base = rawBase.slice(0, 62).trim();
  const isHindi = /[\u0900-\u097f]/.test(`${params.title} ${params.description}`);

  if (isHindi) {
    return {
      titles: [
        `${base} — आगे जो हुआ किसी ने नहीं सोचा! #Shorts`,
        `सबको लगा ये खत्म है... पर तभी! (${base}) #Shorts`,
        `${base} | सबसे खतरनाक ट्विस्ट 😱 #Shorts`,
      ],
      pinnedComment: "अगर आप उसकी जगह होते तो क्या करते? नीचे कमेंट करो 👇🔥",
      hashtags: ["Shorts", "HindiManhwa", "ManhwaRecap", "AnimeHindi", "ViralShorts"],
    };
  }
  return {
    titles: [
      `Wait For The End... ${base} #Shorts`,
      `Everyone Underestimated Him Until This Moment | ${base} #Shorts`,
      `${base} — The Twist Nobody Saw Coming #Shorts`,
    ],
    pinnedComment: "Would you have made the same choice here? Drop your take below 👇",
    hashtags: ["Shorts", "Manhwa", "ManhwaRecap", "AnimeShorts", "Viral"],
  };
}

export async function uploadYouTubeThumbnail(params: {
  accessToken: string;
  videoId: string;
  imageBlob: Blob;
}): Promise<void> {
  const mime = params.imageBlob.type || "image/jpeg";
  const res = await fetch(
    `https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId=${encodeURIComponent(
      params.videoId
    )}&uploadType=media`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${params.accessToken}`,
        "Content-Type": mime,
      },
      body: params.imageBlob,
    }
  );
  if (!res.ok) {
    const txt = await res.text().catch(() => "");
    throw new Error(parseYouTubeError(res.status, txt));
  }
  recordYouTubeQuotaUnits(YOUTUBE_THUMB_UNIT_COST);
}

export type YouTubePrivacyStatus = "private" | "unlisted" | "public";

export interface YouTubeCategoryOption {
  id: string;
  label: string;
}

export const YOUTUBE_CATEGORIES: YouTubeCategoryOption[] = [
  { id: "24", label: "Entertainment" },
  { id: "22", label: "People & Blogs" },
  { id: "23", label: "Comedy" },
  { id: "20", label: "Gaming" },
  { id: "1", label: "Film & Animation" },
  { id: "27", label: "Education" },
  { id: "28", label: "Science & Tech" },
  { id: "17", label: "Sports" },
  { id: "10", label: "Music" },
  { id: "25", label: "News & Politics" },
];

export interface YouTubeUploadParams {
  accessToken: string;
  blob: Blob;
  title: string;
  description: string;
  tags: string[];
  privacyStatus: YouTubePrivacyStatus;
  categoryId: string;
  madeForKids: boolean;
  publishAt?: string | null;
  onProgress?: (pct: number, loadedBytes: number, totalBytes: number) => void;
}

export interface YouTubeUploadResult {
  id: string;
  url: string;
  privacyStatus: YouTubePrivacyStatus;
}

interface GoogleTokenResponse {
  access_token?: string;
  expires_in?: number;
  error?: string;
  error_description?: string;
}

interface GoogleOAuth2Api {
  initTokenClient: (config: {
    client_id: string;
    scope: string;
    callback: (resp: GoogleTokenResponse) => void;
    error_callback?: (err: { type?: string; message?: string }) => void;
  }) => {
    requestAccessToken: (override?: { prompt?: string }) => void;
  };
}

declare global {
  interface Window {
    google?: {
      accounts?: {
        oauth2?: GoogleOAuth2Api;
      };
    };
  }
}

export function getSavedYouTubeClientId(): string {
  const envDefault = (process.env.NEXT_PUBLIC_YOUTUBE_CLIENT_ID || "").trim();
  if (typeof window === "undefined") return envDefault;
  try {
    const saved = window.localStorage.getItem(YOUTUBE_CLIENT_ID_STORAGE_KEY)?.trim() || "";
    return saved || envDefault;
  } catch {
    return envDefault;
  }
}

export function saveYouTubeClientId(clientId: string): void {
  if (typeof window === "undefined") return;
  try {
    const clean = clientId.trim();
    if (!clean) {
      window.localStorage.removeItem(YOUTUBE_CLIENT_ID_STORAGE_KEY);
    } else {
      window.localStorage.setItem(YOUTUBE_CLIENT_ID_STORAGE_KEY, clean);
    }
    window.dispatchEvent(new CustomEvent("clipcat:youtube-client-id-changed", { detail: clean }));
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

let gisLoadPromise: Promise<void> | null = null;

function loadGoogleIdentityScript(): Promise<void> {
  if (typeof window === "undefined") {
    return Promise.reject(new Error("Google sign-in requires a browser."));
  }
  if (window.google?.accounts?.oauth2) {
    return Promise.resolve();
  }
  if (gisLoadPromise) return gisLoadPromise;

  gisLoadPromise = new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(
      `script[src="${GIS_SCRIPT_SRC}"]`
    );
    if (existing) {
      existing.addEventListener("load", () => resolve(), { once: true });
      existing.addEventListener(
        "error",
        () => {
          gisLoadPromise = null;
          reject(new Error("Failed to load Google Identity Services script."));
        },
        { once: true }
      );
      return;
    }

    const script = document.createElement("script");
    script.src = GIS_SCRIPT_SRC;
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = () => {
      gisLoadPromise = null;
      reject(
        new Error(
          "Could not load Google Identity Services. Check your internet connection or ad blocker."
        )
      );
    };
    document.head.appendChild(script);
  });

  return gisLoadPromise;
}

export async function requestYouTubeAccessToken(
  clientId: string
): Promise<{ accessToken: string; expiresAt: number }> {
  const cleanId = clientId.trim();
  if (!cleanId) {
    throw new Error("Paste your free Google OAuth Web Client ID first.");
  }
  await loadGoogleIdentityScript();
  const oauth2 = window.google?.accounts?.oauth2;
  if (!oauth2) {
    throw new Error("Google OAuth2 client failed to initialize.");
  }

  return new Promise<{ accessToken: string; expiresAt: number }>((resolve, reject) => {
    const tokenClient = oauth2.initTokenClient({
      client_id: cleanId,
      scope: YOUTUBE_UPLOAD_SCOPE,
      callback: (resp) => {
        if (resp.error || !resp.access_token) {
          reject(
            new Error(
              resp.error_description ||
                resp.error ||
                "Google authorization was cancelled."
            )
          );
          return;
        }
        const ttlSec = Math.max(60, Number(resp.expires_in || 3500) - 60);
        resolve({
          accessToken: resp.access_token,
          expiresAt: Date.now() + ttlSec * 1000,
        });
      },
      error_callback: (err) => {
        reject(
          new Error(
            err?.message ||
              (err?.type === "popup_closed"
                ? "Google sign-in popup was closed."
                : "Google sign-in popup was blocked or failed.")
          )
        );
      },
    });
    tokenClient.requestAccessToken({ prompt: "" });
  });
}

function parseYouTubeError(status: number, bodyText: string): string {
  try {
    const parsed = JSON.parse(bodyText) as {
      error?: { message?: string; errors?: { reason?: string; message?: string }[] };
    };
    const msg = parsed.error?.errors?.[0]?.message || parsed.error?.message;
    const reason = parsed.error?.errors?.[0]?.reason;
    if (reason === "quotaExceeded") {
      return "YouTube daily API quota exceeded (resets at midnight PT). Use 'Share to YouTube App' below for zero-quota posting.";
    }
    if (reason === "uploadLimitExceeded") {
      return "Your YouTube channel hit its daily upload limit.";
    }
    if (msg) return `YouTube API (${status}): ${msg}`;
  } catch {
    // Non-JSON response
  }
  return `YouTube upload failed (${status}): ${bodyText.slice(0, 180) || "Unknown error"}`;
}

export async function uploadVideoToYouTubeResumable(
  params: YouTubeUploadParams
): Promise<YouTubeUploadResult> {
  const {
    accessToken,
    blob,
    title,
    description,
    tags,
    privacyStatus,
    categoryId,
    madeForKids,
    publishAt,
    onProgress,
  } = params;

  const cleanTitle = title.trim().slice(0, 100);
  if (!cleanTitle) {
    throw new Error("Video title is required.");
  }

  const statusPayload: Record<string, unknown> = {
    privacyStatus,
    selfDeclaredMadeForKids: Boolean(madeForKids),
  };
  if (privacyStatus === "private" && publishAt) {
    statusPayload.publishAt = publishAt;
  }

  const metadata = {
    snippet: {
      title: cleanTitle,
      description: description.trim().slice(0, 5000),
      tags: tags
        .map((t) => t.trim().replace(/^#/, ""))
        .filter(Boolean)
        .slice(0, 30),
      categoryId: categoryId || "24",
    },
    status: statusPayload,
  };

  const initRes = await fetch(
    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": String(blob.size),
        "X-Upload-Content-Type": "video/mp4",
      },
      body: JSON.stringify(metadata),
    }
  );

  if (!initRes.ok) {
    const errText = await initRes.text().catch(() => "");
    throw new Error(parseYouTubeError(initRes.status, errText));
  }

  const uploadUrl = initRes.headers.get("location");
  if (!uploadUrl) {
    throw new Error("YouTube did not return a resumable upload URL.");
  }

  const uploadedData = await new Promise<{ id?: string }>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", uploadUrl, true);
    xhr.setRequestHeader("Content-Type", "video/mp4");

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) {
        const pct = Math.max(0, Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        onProgress(pct, ev.loaded, ev.total);
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText || "{}") as { id?: string });
        } catch {
          reject(new Error("YouTube finished uploading but returned invalid JSON."));
        }
      } else {
        reject(new Error(parseYouTubeError(xhr.status, xhr.responseText || "")));
      }
    };

    xhr.onerror = () => {
      reject(new Error("Network error while uploading video bytes to YouTube."));
    };

    xhr.onabort = () => {
      reject(new Error("YouTube upload was aborted."));
    };

    xhr.send(blob);
  });

  const videoId = uploadedData.id;
  if (!videoId) {
    throw new Error("YouTube response did not include a video ID.");
  }

  return {
    id: videoId,
    url: `https://youtube.com/shorts/${videoId}`,
    privacyStatus,
  };
}

export function canShareVideoFiles(): boolean {
  if (typeof navigator === "undefined" || typeof navigator.share !== "function") {
    return false;
  }
  return typeof navigator.canShare === "function";
}

export async function shareVideoNative(params: {
  blob: Blob;
  fileName: string;
  title: string;
  text: string;
}): Promise<"shared" | "unsupported" | "cancelled"> {
  if (typeof navigator === "undefined" || typeof navigator.share !== "function") {
    return "unsupported";
  }

  const safeName = params.fileName.replace(/[^a-zA-Z0-9._-]+/g, "_") || "clipcat_short.mp4";
  const file = new File([params.blob], safeName.endsWith(".mp4") ? safeName : `${safeName}.mp4`, {
    type: "video/mp4",
  });

  const shareData: ShareData = {
    title: params.title.slice(0, 100),
    text: params.text.slice(0, 2000),
    files: [file],
  };

  if (typeof navigator.canShare === "function" && !navigator.canShare(shareData)) {
    return "unsupported";
  }

  try {
    await navigator.share(shareData);
    return "shared";
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return "cancelled";
    }
    throw err;
  }
}
