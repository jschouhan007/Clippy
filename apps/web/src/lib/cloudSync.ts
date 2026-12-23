import {
  getRemoteBackendConfig,
  normalizeRemoteOrigin,
  setRemoteBackendConfig,
} from "@/lib/api";
import { A11yPrefs, applyA11yPrefsToDom, getA11yPrefs } from "@/lib/a11yPrefs";
import { BRAND_KIT_STORAGE_KEY, BrandKit, getBrandKit } from "@/lib/brandKit";
import {
  A11Y_PREFS_STORAGE_KEY,
  getSavedNotebookLinks,
  normalizeNotebookUrl,
  SavedNotebookLinks,
  saveNotebookLinks,
  SERIES_GLOSSARY_STORAGE_KEY,
  YOUTUBE_HISTORY_STORAGE_KEY,
  YOUTUBE_QUOTA_STORAGE_KEY,
} from "@/lib/smartConnect";
import {
  getSavedYouTubeClientId,
  getYouTubeUploadHistory,
  YOUTUBE_CLIENT_ID_STORAGE_KEY,
  YouTubeUploadHistoryItem,
} from "@/lib/youtubeUpload";

export const SYNC_SECRET_STORAGE_KEY = "clipcat.sync_secret.v1";
export const SYNC_META_STORAGE_KEY = "clipcat.sync_meta.v1";

export interface CloudSyncState {
  url?: string;
  token?: string;
  notebooks?: {
    colab?: string;
    kaggle?: string;
    colabCpu?: string;
    kaggleCpu?: string;
  };
  youtubeClientId?: string;
  youtubeHistory?: YouTubeUploadHistoryItem[];
  youtubeQuota?: {
    dayKey: string;
    unitsUsed: number;
  };
  brandKit?: Partial<BrandKit>;
  seriesGlossaries?: Record<string, string>;
  a11yPrefs?: Partial<A11yPrefs>;
  updatedAt: string;
  updatedBy?: string;
}

export interface CloudSyncMeta {
  lastSyncedAt: string;
  lastDirection: "push" | "pull";
  updatedBy?: string;
}

export interface CloudSyncProbe {
  configured: boolean;
  secretConfigured: boolean;
  blobConfigured: boolean;
}

// Guard to prevent echoing pulled cloud updates straight back up to Vercel
let isApplyingRemoteSync = false;
let pendingPushTimer: number | null = null;
let pendingPushPatch: Record<string, unknown> = {};

export function getSavedSyncSecret(): string {
  if (typeof window === "undefined") return "";
  try {
    return (window.localStorage.getItem(SYNC_SECRET_STORAGE_KEY) || "").trim();
  } catch {
    return "";
  }
}

export function saveSyncSecret(secret: string): void {
  if (typeof window === "undefined") return;
  const clean = secret.trim();
  try {
    if (!clean) {
      window.localStorage.removeItem(SYNC_SECRET_STORAGE_KEY);
    } else {
      window.localStorage.setItem(SYNC_SECRET_STORAGE_KEY, clean);
    }
    window.dispatchEvent(new CustomEvent("clipcat:sync-secret-changed", { detail: clean }));
  } catch {
    // Ignore storage error
  }
}

export function getCloudSyncMeta(): CloudSyncMeta | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(SYNC_META_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as CloudSyncMeta) : null;
  } catch {
    return null;
  }
}

function setCloudSyncMeta(meta: CloudSyncMeta): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(SYNC_META_STORAGE_KEY, JSON.stringify(meta));
    window.dispatchEvent(new CustomEvent("clipcat:sync-meta-changed", { detail: meta }));
  } catch {
    // Ignore storage error
  }
}

export function collectLocalSettingsBundle(): Omit<CloudSyncState, "updatedAt" | "updatedBy" | "url" | "token"> {
  if (typeof window === "undefined") return {};
  const notebooks = getSavedNotebookLinks();
  const youtubeClientId = getSavedYouTubeClientId();
  const youtubeHistory = getYouTubeUploadHistory();
  let youtubeQuota: { dayKey: string; unitsUsed: number } | undefined;
  try {
    const qRaw = window.localStorage.getItem(YOUTUBE_QUOTA_STORAGE_KEY);
    if (qRaw) {
      const q = JSON.parse(qRaw) as { dayKey?: string; unitsUsed?: number };
      if (q.dayKey && Number.isFinite(q.unitsUsed)) {
        youtubeQuota = { dayKey: q.dayKey, unitsUsed: Number(q.unitsUsed) };
      }
    }
  } catch {
    youtubeQuota = undefined;
  }
  const brandKit = getBrandKit();
  let seriesGlossaries: Record<string, string> = {};
  try {
    const gRaw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
    if (gRaw) seriesGlossaries = JSON.parse(gRaw) as Record<string, string>;
  } catch {
    seriesGlossaries = {};
  }
  const a11yPrefs = getA11yPrefs();

  return {
    ...(notebooks.colab || notebooks.kaggle || notebooks.colabCpu || notebooks.kaggleCpu
      ? { notebooks }
      : {}),
    ...(youtubeClientId ? { youtubeClientId } : {}),
    ...(youtubeHistory.length > 0 ? { youtubeHistory } : {}),
    ...(youtubeQuota ? { youtubeQuota } : {}),
    brandKit,
    ...(Object.keys(seriesGlossaries).length > 0 ? { seriesGlossaries } : {}),
    a11yPrefs,
  };
}

export async function probeCloudSyncServer(): Promise<CloudSyncProbe> {
  try {
    const res = await fetch("/api/tunnel-sync?probe=1", { cache: "no-store" });
    if (!res.ok) {
      return { configured: false, secretConfigured: false, blobConfigured: false };
    }
    const j = (await res.json()) as Partial<CloudSyncProbe>;
    return {
      configured: Boolean(j.configured),
      secretConfigured: Boolean(j.secretConfigured),
      blobConfigured: Boolean(j.blobConfigured),
    };
  } catch {
    return { configured: false, secretConfigured: false, blobConfigured: false };
  }
}

function detectDeviceLabel(): string {
  if (typeof navigator === "undefined") return "web";
  return /android|iphone|ipad|mobile/i.test(navigator.userAgent || "") ? "phone" : "pc";
}

export interface PushTunnelPayload {
  url?: string;
  token?: string;
  notebooks?: SavedNotebookLinks;
  youtubeClientId?: string;
  youtubeHistory?: YouTubeUploadHistoryItem[];
  youtubeQuota?: { dayKey: string; unitsUsed: number };
  brandKit?: Partial<BrandKit>;
  seriesGlossaries?: Record<string, string>;
  a11yPrefs?: Partial<A11yPrefs>;
  includeAllLocalSettings?: boolean;
  secretOverride?: string;
}

export async function pushTunnelToCloud(
  payload: PushTunnelPayload
): Promise<{ ok: boolean; state?: CloudSyncState; error?: string }> {
  const secret = (payload.secretOverride ?? getSavedSyncSecret()).trim();
  if (!secret) {
    return { ok: false, error: "Enter your Sync Passcode first." };
  }

  const baseSettings = payload.includeAllLocalSettings ? collectLocalSettingsBundle() : {};
  const body: Record<string, unknown> = {
    ...baseSettings,
    ...(payload.url ? { url: normalizeRemoteOrigin(payload.url) } : {}),
    ...(payload.token ? { token: payload.token.trim() } : {}),
    ...(payload.notebooks !== undefined ? { notebooks: payload.notebooks } : {}),
    ...(payload.youtubeClientId !== undefined ? { youtubeClientId: payload.youtubeClientId } : {}),
    ...(payload.youtubeHistory !== undefined ? { youtubeHistory: payload.youtubeHistory } : {}),
    ...(payload.youtubeQuota !== undefined ? { youtubeQuota: payload.youtubeQuota } : {}),
    ...(payload.brandKit !== undefined ? { brandKit: payload.brandKit } : {}),
    ...(payload.seriesGlossaries !== undefined ? { seriesGlossaries: payload.seriesGlossaries } : {}),
    ...(payload.a11yPrefs !== undefined ? { a11yPrefs: payload.a11yPrefs } : {}),
    updatedBy: detectDeviceLabel(),
  };

  try {
    const res = await fetch("/api/tunnel-sync", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-clipcat-sync-secret": secret,
      },
      body: JSON.stringify(body),
    });
    const j = (await res.json().catch(() => ({}))) as {
      ok?: boolean;
      state?: CloudSyncState;
      error?: string;
    };
    if (!res.ok || !j.ok || !j.state) {
      return { ok: false, error: j.error || `Cloud sync push failed (${res.status})` };
    }
    setCloudSyncMeta({
      lastSyncedAt: j.state.updatedAt,
      lastDirection: "push",
      updatedBy: j.state.updatedBy,
    });
    return { ok: true, state: j.state };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : "Network error during sync push." };
  }
}

/**
 * Debounced background push for local settings changes (YouTube Client ID, Brand Kit,
 * notebooks, glossaries, accessibility prefs). Skipped while applying pulled cloud updates.
 */
export function scheduleCloudSyncPush(patch: Omit<PushTunnelPayload, "secretOverride">): void {
  if (typeof window === "undefined" || isApplyingRemoteSync) return;
  if (!getSavedSyncSecret()) return;
  pendingPushPatch = { ...pendingPushPatch, ...patch };
  if (pendingPushTimer !== null) {
    window.clearTimeout(pendingPushTimer);
  }
  pendingPushTimer = window.setTimeout(() => {
    const batch = pendingPushPatch;
    pendingPushPatch = {};
    pendingPushTimer = null;
    void pushTunnelToCloud(batch as PushTunnelPayload);
  }, 850);
}

export interface PullTunnelResult {
  ok: boolean;
  updatedTunnel: boolean;
  updatedNotebooks: boolean;
  updatedSettings: string[];
  state?: CloudSyncState | null;
  error?: string;
}

export async function pullTunnelFromCloud(opts?: {
  force?: boolean;
  currentOffline?: boolean;
  secretOverride?: string;
}): Promise<PullTunnelResult> {
  const secret = (opts?.secretOverride ?? getSavedSyncSecret()).trim();
  if (!secret) {
    return {
      ok: false,
      updatedTunnel: false,
      updatedNotebooks: false,
      updatedSettings: [],
      error: "No Sync Passcode set.",
    };
  }

  try {
    const res = await fetch("/api/tunnel-sync", {
      method: "GET",
      headers: { "x-clipcat-sync-secret": secret },
      cache: "no-store",
    });
    const j = (await res.json().catch(() => ({}))) as {
      ok?: boolean;
      state?: CloudSyncState | null;
      error?: string;
    };
    if (!res.ok || !j.ok) {
      return {
        ok: false,
        updatedTunnel: false,
        updatedNotebooks: false,
        updatedSettings: [],
        error: j.error || `Cloud sync pull failed (${res.status})`,
      };
    }

    const state = j.state;
    if (!state) {
      return {
        ok: true,
        updatedTunnel: false,
        updatedNotebooks: false,
        updatedSettings: [],
        state: null,
      };
    }

    const meta = getCloudSyncMeta();
    const localTs = meta?.lastSyncedAt ? Date.parse(meta.lastSyncedAt) : 0;
    const cloudTs = state.updatedAt ? Date.parse(state.updatedAt) : 0;
    const isNewer = Number.isFinite(cloudTs) && cloudTs > localTs;

    let updatedTunnel = false;
    let updatedNotebooks = false;
    const updatedSettings: string[] = [];

    isApplyingRemoteSync = true;
    try {
      // 1. Active GPU Tunnel + Token
      const cloudUrl = state.url ? normalizeRemoteOrigin(state.url) : "";
      const cloudToken = state.token ? state.token.trim() : "";
      const curRemote = getRemoteBackendConfig();
      const differs =
        Boolean(cloudUrl && cloudToken) &&
        (!curRemote || curRemote.url !== cloudUrl || curRemote.token !== cloudToken);

      if (differs && (opts?.force || opts?.currentOffline || isNewer || !curRemote)) {
        setRemoteBackendConfig({ url: cloudUrl, token: cloudToken });
        updatedTunnel = true;
        updatedSettings.push("Tunnel");
      }

      // 2. Saved Colab / Kaggle Notebook Links (GPU T4 + CPU backups)
      if (state.notebooks) {
        const curNb = getSavedNotebookLinks();
        const nextColab = normalizeNotebookUrl(state.notebooks.colab || "") || "";
        const nextKaggle = normalizeNotebookUrl(state.notebooks.kaggle || "") || "";
        const nextColabCpu = normalizeNotebookUrl(state.notebooks.colabCpu || "") || "";
        const nextKaggleCpu = normalizeNotebookUrl(state.notebooks.kaggleCpu || "") || "";
        const hasAnyIncoming = Boolean(nextColab || nextKaggle || nextColabCpu || nextKaggleCpu);
        const hasAnyLocal = Boolean(curNb.colab || curNb.kaggle || curNb.colabCpu || curNb.kaggleCpu);
        const nbChanged =
          nextColab !== curNb.colab ||
          nextKaggle !== curNb.kaggle ||
          nextColabCpu !== curNb.colabCpu ||
          nextKaggleCpu !== curNb.kaggleCpu;
        if (hasAnyIncoming && (opts?.force || isNewer || !hasAnyLocal) && nbChanged) {
          saveNotebookLinks({
            colab: nextColab || curNb.colab,
            kaggle: nextKaggle || curNb.kaggle,
            colabCpu: nextColabCpu || curNb.colabCpu,
            kaggleCpu: nextKaggleCpu || curNb.kaggleCpu,
          });
          updatedNotebooks = true;
          updatedSettings.push("Notebooks");
        }
      }

      // 3. YouTube OAuth Client ID
      if (typeof state.youtubeClientId === "string" && state.youtubeClientId.trim()) {
        const curYt = (window.localStorage.getItem(YOUTUBE_CLIENT_ID_STORAGE_KEY) || "").trim();
        const nextYt = state.youtubeClientId.trim();
        if (nextYt !== curYt && (opts?.force || isNewer || !curYt)) {
          window.localStorage.setItem(YOUTUBE_CLIENT_ID_STORAGE_KEY, nextYt);
          window.dispatchEvent(
            new CustomEvent("clipcat:youtube-client-id-changed", { detail: nextYt })
          );
          updatedSettings.push("YouTube Client ID");
        }
      }

      // 4. YouTube Upload History (always safe additive merge by video ID)
      if (Array.isArray(state.youtubeHistory) && state.youtubeHistory.length > 0) {
        const curHist = getYouTubeUploadHistory();
        const byId = new Map<string, YouTubeUploadHistoryItem>();
        for (const item of [...state.youtubeHistory, ...curHist]) {
          if (item?.id && !byId.has(item.id)) byId.set(item.id, item);
        }
        const merged = Array.from(byId.values())
          .sort((a, b) => (b.uploadedAt || "").localeCompare(a.uploadedAt || ""))
          .slice(0, 100);
        if (merged.length !== curHist.length) {
          window.localStorage.setItem(YOUTUBE_HISTORY_STORAGE_KEY, JSON.stringify(merged));
          updatedSettings.push("YouTube History");
        }
      }

      // 5. YouTube Daily Quota (keep highest count for current day)
      if (state.youtubeQuota?.dayKey) {
        let curQ: { dayKey?: string; unitsUsed?: number } = {};
        try {
          const raw = window.localStorage.getItem(YOUTUBE_QUOTA_STORAGE_KEY);
          if (raw) curQ = JSON.parse(raw) as { dayKey?: string; unitsUsed?: number };
        } catch {
          curQ = {};
        }
        const q = state.youtubeQuota;
        if (
          !curQ.dayKey ||
          q.dayKey > curQ.dayKey ||
          (q.dayKey === curQ.dayKey && Number(q.unitsUsed) > Number(curQ.unitsUsed || 0))
        ) {
          window.localStorage.setItem(
            YOUTUBE_QUOTA_STORAGE_KEY,
            JSON.stringify({ dayKey: q.dayKey, unitsUsed: Number(q.unitsUsed || 0) })
          );
        }
      }

      // 6. Brand Kit (channel name, watermark, default voice/lang/captions/outro)
      if (state.brandKit && typeof state.brandKit === "object") {
        const curKit = getBrandKit();
        const mergedKit = { ...curKit, ...state.brandKit };
        if (
          JSON.stringify(mergedKit) !== JSON.stringify(curKit) &&
          (opts?.force || isNewer || !curKit.channelName)
        ) {
          window.localStorage.setItem(BRAND_KIT_STORAGE_KEY, JSON.stringify(mergedKit));
          window.dispatchEvent(new CustomEvent("clipcat:brand-kit-changed", { detail: mergedKit }));
          updatedSettings.push("Brand Kit");
        }
      }

      // 7. Series Character Glossaries (additive merge)
      if (state.seriesGlossaries && typeof state.seriesGlossaries === "object") {
        let curMap: Record<string, string> = {};
        try {
          const raw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
          if (raw) curMap = JSON.parse(raw) as Record<string, string>;
        } catch {
          curMap = {};
        }
        const mergedMap = { ...curMap, ...state.seriesGlossaries };
        if (JSON.stringify(mergedMap) !== JSON.stringify(curMap)) {
          window.localStorage.setItem(SERIES_GLOSSARY_STORAGE_KEY, JSON.stringify(mergedMap));
          updatedSettings.push("Glossaries");
        }
      }

      // 8. Accessibility Preferences (High Contrast, Reduced Motion)
      if (state.a11yPrefs && typeof state.a11yPrefs === "object") {
        const curA11y = getA11yPrefs();
        const nextA11y: A11yPrefs = {
          highContrast: Boolean(state.a11yPrefs.highContrast ?? curA11y.highContrast),
          reduceMotion: Boolean(state.a11yPrefs.reduceMotion ?? curA11y.reduceMotion),
        };
        if (
          (nextA11y.highContrast !== curA11y.highContrast ||
            nextA11y.reduceMotion !== curA11y.reduceMotion) &&
          (opts?.force || isNewer)
        ) {
          window.localStorage.setItem(A11Y_PREFS_STORAGE_KEY, JSON.stringify(nextA11y));
          applyA11yPrefsToDom(nextA11y);
          window.dispatchEvent(new CustomEvent("clipcat:a11y-changed", { detail: nextA11y }));
          updatedSettings.push("Display Prefs");
        }
      }
    } finally {
      isApplyingRemoteSync = false;
    }

    setCloudSyncMeta({
      lastSyncedAt: state.updatedAt,
      lastDirection: "pull",
      updatedBy: state.updatedBy,
    });

    if (updatedTunnel) {
      window.dispatchEvent(new CustomEvent("clipcat:backend-reconnected"));
    }

    return { ok: true, updatedTunnel, updatedNotebooks, updatedSettings, state };
  } catch (err) {
    return {
      ok: false,
      updatedTunnel: false,
      updatedNotebooks: false,
      updatedSettings: [],
      error: err instanceof Error ? err.message : "Network error during sync pull.",
    };
  }
}
