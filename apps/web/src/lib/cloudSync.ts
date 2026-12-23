import {
  getRemoteBackendConfig,
  normalizeRemoteOrigin,
  setRemoteBackendConfig,
} from "@/lib/api";
import {
  getSavedNotebookLinks,
  normalizeNotebookUrl,
  SavedNotebookLinks,
  saveNotebookLinks,
} from "@/lib/smartConnect";

export const SYNC_SECRET_STORAGE_KEY = "clipcat.sync_secret.v1";
export const SYNC_META_STORAGE_KEY = "clipcat.sync_meta.v1";

export interface CloudSyncState {
  url?: string;
  token?: string;
  notebooks?: {
    colab?: string;
    kaggle?: string;
  };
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

export async function pushTunnelToCloud(payload: {
  url?: string;
  token?: string;
  notebooks?: SavedNotebookLinks;
  secretOverride?: string;
}): Promise<{ ok: boolean; state?: CloudSyncState; error?: string }> {
  const secret = (payload.secretOverride ?? getSavedSyncSecret()).trim();
  if (!secret) {
    return { ok: false, error: "Enter your Sync Passcode first." };
  }

  try {
    const res = await fetch("/api/tunnel-sync", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-clipcat-sync-secret": secret,
      },
      body: JSON.stringify({
        ...(payload.url ? { url: normalizeRemoteOrigin(payload.url) } : {}),
        ...(payload.token ? { token: payload.token.trim() } : {}),
        ...(payload.notebooks ? { notebooks: payload.notebooks } : {}),
        updatedBy: detectDeviceLabel(),
      }),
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

export interface PullTunnelResult {
  ok: boolean;
  updatedTunnel: boolean;
  updatedNotebooks: boolean;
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
    return { ok: false, updatedTunnel: false, updatedNotebooks: false, error: "No Sync Passcode set." };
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
        error: j.error || `Cloud sync pull failed (${res.status})`,
      };
    }

    const state = j.state;
    if (!state) {
      return { ok: true, updatedTunnel: false, updatedNotebooks: false, state: null };
    }

    const meta = getCloudSyncMeta();
    const localTs = meta?.lastSyncedAt ? Date.parse(meta.lastSyncedAt) : 0;
    const cloudTs = state.updatedAt ? Date.parse(state.updatedAt) : 0;
    const isNewer = Number.isFinite(cloudTs) && cloudTs > localTs;

    let updatedTunnel = false;
    let updatedNotebooks = false;

    const cloudUrl = state.url ? normalizeRemoteOrigin(state.url) : "";
    const cloudToken = state.token ? state.token.trim() : "";
    const curRemote = getRemoteBackendConfig();
    const differs =
      Boolean(cloudUrl && cloudToken) &&
      (!curRemote || curRemote.url !== cloudUrl || curRemote.token !== cloudToken);

    if (differs && (opts?.force || opts?.currentOffline || isNewer || !curRemote)) {
      setRemoteBackendConfig({ url: cloudUrl, token: cloudToken });
      updatedTunnel = true;
    }

    if (state.notebooks) {
      const curNb = getSavedNotebookLinks();
      const nextColab = normalizeNotebookUrl(state.notebooks.colab || "") || "";
      const nextKaggle = normalizeNotebookUrl(state.notebooks.kaggle || "") || "";
      if (
        (nextColab || nextKaggle) &&
        (opts?.force || isNewer || (!curNb.colab && !curNb.kaggle)) &&
        (nextColab !== curNb.colab || nextKaggle !== curNb.kaggle)
      ) {
        saveNotebookLinks({
          colab: nextColab || curNb.colab,
          kaggle: nextKaggle || curNb.kaggle,
        });
        updatedNotebooks = true;
      }
    }

    setCloudSyncMeta({
      lastSyncedAt: state.updatedAt,
      lastDirection: "pull",
      updatedBy: state.updatedBy,
    });

    if (updatedTunnel) {
      window.dispatchEvent(new CustomEvent("clipcat:backend-reconnected"));
    }

    return { ok: true, updatedTunnel, updatedNotebooks, state };
  } catch (err) {
    return {
      ok: false,
      updatedTunnel: false,
      updatedNotebooks: false,
      error: err instanceof Error ? err.message : "Network error during sync pull.",
    };
  }
}
