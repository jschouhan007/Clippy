import { getRemoteBackendConfig, normalizeRemoteOrigin, setRemoteBackendConfig } from "@/lib/api";
import { getSavedYouTubeClientId, saveYouTubeClientId } from "@/lib/youtubeUpload";

export const NOTEBOOK_LINKS_STORAGE_KEY = "clipcat.notebook_links.v1";
export const SERIES_GLOSSARY_STORAGE_KEY = "clipcat.series_glossary.v1";
export const A11Y_PREFS_STORAGE_KEY = "clipcat.a11y_prefs.v1";
export const YOUTUBE_QUOTA_STORAGE_KEY = "clipcat.youtube_quota.v1";
export const YOUTUBE_HISTORY_STORAGE_KEY = "clipcat.youtube_history.v1";
export const FOLDER_PREFS_STORAGE_KEY = "clipcat.download_folder_prefs.v1";

export interface SavedNotebookLinks {
  colab: string;
  kaggle: string;
  colabCpu: string;
  kaggleCpu: string;
}

export interface SmartConnectParsed {
  url: string;
  token: string;
}

export interface TunnelHealthResult {
  online: boolean;
  latencyMs: number | null;
  encoder?: string;
  cudaAvailable?: boolean;
  whisperDevice?: string;
  error?: string;
}

export interface ClipCatSyncPayload {
  v: 1;
  notebooks?: SavedNotebookLinks;
  remoteUrl?: string;
  remoteToken?: string;
  youtubeClientId?: string;
  seriesGlossaries?: Record<string, string>;
}

export function normalizeNotebookUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  const candidate = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

export function getSavedNotebookLinks(): SavedNotebookLinks {
  if (typeof window === "undefined") {
    return { colab: "", kaggle: "", colabCpu: "", kaggleCpu: "" };
  }
  try {
    const raw = window.localStorage.getItem(NOTEBOOK_LINKS_STORAGE_KEY);
    if (!raw) return { colab: "", kaggle: "", colabCpu: "", kaggleCpu: "" };
    const parsed = JSON.parse(raw) as Partial<SavedNotebookLinks>;
    return {
      colab: normalizeNotebookUrl(parsed.colab || "") || "",
      kaggle: normalizeNotebookUrl(parsed.kaggle || "") || "",
      colabCpu: normalizeNotebookUrl(parsed.colabCpu || "") || "",
      kaggleCpu: normalizeNotebookUrl(parsed.kaggleCpu || "") || "",
    };
  } catch {
    return { colab: "", kaggle: "", colabCpu: "", kaggleCpu: "" };
  }
}

export function saveNotebookLinks(links: SavedNotebookLinks): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(NOTEBOOK_LINKS_STORAGE_KEY, JSON.stringify(links));
  window.dispatchEvent(new CustomEvent("clipcat:notebooks-changed", { detail: links }));
}

/**
 * Parse a full pasted Colab or Kaggle console snippet like:
 *   Colab Tunnel URL : https://abc-xyz.trycloudflare.com
 *   Access Token     : VHjTZcKsqbRd-Xb5mrjl3kmcNMDzifmv
 */
export function parseSmartConnectSnippet(raw: string): SmartConnectParsed | null {
  const text = raw.trim();
  if (!text) return null;

  const urlMatch = text.match(/https?:\/\/[^\s"'<>|]+/i);
  let url = urlMatch ? normalizeRemoteOrigin(urlMatch[0].replace(/[.,;)]+$/, "")) : "";

  let token = "";
  const explicitToken = text.match(
    /(?:access\s*token|bearer\s*token|session\s*token|token)\s*[:=]\s*([A-Za-z0-9._~+/=-]{8,160})/i
  );
  if (explicitToken?.[1]) {
    token = explicitToken[1].trim();
  } else {
    // Fallback: look for a standalone token-like string on another word/line after removing URL
    const withoutUrl = urlMatch ? text.replace(urlMatch[0], " ") : text;
    const candidates = withoutUrl
      .split(/[\s,;]+/)
      .map((s) => s.trim())
      .filter((s) => /^[A-Za-z0-9._-]{16,120}$/.test(s) && !s.includes("http"));
    if (candidates.length === 1) {
      token = candidates[0];
    }
  }

  if (!url && !token) return null;
  // Strip accidental trailing "Access Token..." appended to URL without space/newline
  if (url && url.toLowerCase().includes("access")) {
    const clean = url.match(/^(https?:\/\/[a-z0-9.-]+)/i);
    if (clean?.[1]) url = clean[1];
  }

  return { url, token };
}

export async function probeTunnelHealth(timeoutMs = 15000): Promise<TunnelHealthResult> {
  const remote = getRemoteBackendConfig();
  if (!remote) {
    return { online: false, latencyMs: null, error: "Not using remote tunnel" };
  }
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  const started = performance.now();
  try {
    // Hit ultra-fast zero-subprocess /api/v1/health so busy GPU renders never trigger false timeouts
    const extra: Record<string, string> = {};
    const low = remote.url.toLowerCase();
    if (low.includes("ngrok")) extra["ngrok-skip-browser-warning"] = "true";
    if (low.includes("pinggy")) extra["X-Pinggy-No-Screen"] = "true";
    const res = await fetch(`${remote.url}/api/v1/health`, {
      method: "GET",
      headers: { Authorization: `Bearer ${remote.token}`, ...extra },
      cache: "no-store",
      signal: controller.signal,
    });
    const latencyMs = Math.max(1, Math.round(performance.now() - started));
    if (!res.ok) {
      return {
        online: false,
        latencyMs,
        error: res.status === 401 || res.status === 403 ? "Token rejected" : `HTTP ${res.status}`,
      };
    }
    return {
      online: true,
      latencyMs,
    };
  } catch (err) {
    let msg =
      err instanceof DOMException && err.name === "AbortError"
        ? "Tunnel timed out (busy)"
        : "Tunnel unreachable";
    // Diagnose real tunnel error (e.g. ERR_NGROK_3200 offline vs CORS) server-side
    try {
      const checkRes = await fetch("/api/tunnel-check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: remote.url, token: remote.token }),
        cache: "no-store",
      });
      if (checkRes.ok) {
        const diag = (await checkRes.json()) as { reason?: string; errorCode?: string | null };
        if (diag.reason && diag.errorCode) {
          msg = diag.reason;
        }
      }
    } catch {
      // Keep original fallback message
    }
    return { online: false, latencyMs: null, error: msg };
  } finally {
    window.clearTimeout(timer);
  }
}

function toBase64Url(str: string): string {
  const bytes = new TextEncoder().encode(str);
  let binary = "";
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromBase64Url(b64u: string): string {
  const b64 = b64u.replace(/-/g, "+").replace(/_/g, "/");
  const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}

export function buildSyncShareUrl(options?: { includeToken?: boolean }): string {
  const notebooks = getSavedNotebookLinks();
  const remote = getRemoteBackendConfig();
  const youtubeClientId = getSavedYouTubeClientId();
  let seriesGlossaries: Record<string, string> = {};
  try {
    const raw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
    if (raw) seriesGlossaries = JSON.parse(raw) as Record<string, string>;
  } catch {
    seriesGlossaries = {};
  }

  const payload: ClipCatSyncPayload = {
    v: 1,
    notebooks,
    ...(remote?.url ? { remoteUrl: remote.url } : {}),
    ...(options?.includeToken && remote?.token ? { remoteToken: remote.token } : {}),
    ...(youtubeClientId ? { youtubeClientId } : {}),
    ...(Object.keys(seriesGlossaries).length > 0 ? { seriesGlossaries } : {}),
  };

  const origin = typeof window !== "undefined" ? window.location.origin : "https://clipcat.app";
  const encoded = toBase64Url(JSON.stringify(payload));
  return `${origin}/#clipcat-sync=${encoded}`;
}

export function decodeSyncPayloadFromHash(hash: string): ClipCatSyncPayload | null {
  if (!hash || !hash.includes("clipcat-sync=")) return null;
  try {
    const m = hash.match(/clipcat-sync=([A-Za-z0-9_-]+)/);
    if (!m?.[1]) return null;
    const parsed = JSON.parse(fromBase64Url(m[1])) as Partial<ClipCatSyncPayload>;
    if (parsed.v !== 1) return null;
    return parsed as ClipCatSyncPayload;
  } catch {
    return null;
  }
}

export function applySyncPayload(payload: ClipCatSyncPayload): string[] {
  const applied: string[] = [];
  if (payload.notebooks) {
    const colab = normalizeNotebookUrl(payload.notebooks.colab || "") || "";
    const kaggle = normalizeNotebookUrl(payload.notebooks.kaggle || "") || "";
    const colabCpu = normalizeNotebookUrl(payload.notebooks.colabCpu || "") || "";
    const kaggleCpu = normalizeNotebookUrl(payload.notebooks.kaggleCpu || "") || "";
    if (colab || kaggle || colabCpu || kaggleCpu) {
      saveNotebookLinks({ colab, kaggle, colabCpu, kaggleCpu });
      applied.push("Notebook Links");
    }
  }
  if (payload.remoteUrl && payload.remoteToken) {
    setRemoteBackendConfig({ url: payload.remoteUrl, token: payload.remoteToken });
    applied.push("Active Tunnel + Token");
  }
  if (payload.youtubeClientId) {
    saveYouTubeClientId(payload.youtubeClientId);
    applied.push("YouTube OAuth Client ID");
  }
  if (payload.seriesGlossaries && typeof payload.seriesGlossaries === "object") {
    try {
      const existingRaw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
      const existing = existingRaw ? (JSON.parse(existingRaw) as Record<string, string>) : {};
      const merged = { ...existing, ...payload.seriesGlossaries };
      window.localStorage.setItem(SERIES_GLOSSARY_STORAGE_KEY, JSON.stringify(merged));
      applied.push("Series Character Glossaries");
    } catch {
      // Ignore storage error
    }
  }
  return applied;
}

export interface ClipCatBackupFile {
  app: "ClipCat AI";
  version: 1;
  exportedAt: string;
  notebooks: SavedNotebookLinks;
  youtubeClientId: string;
  seriesGlossaries: Record<string, string>;
  a11yPrefs: Record<string, unknown>;
  youtubeHistory: unknown[];
  downloadFolderPrefs: Record<string, unknown>;
}

export function exportFullBackupJson(): string {
  const readJson = <T>(key: string, fallback: T): T => {
    try {
      const raw = window.localStorage.getItem(key);
      return raw ? (JSON.parse(raw) as T) : fallback;
    } catch {
      return fallback;
    }
  };
  const backup: ClipCatBackupFile = {
    app: "ClipCat AI",
    version: 1,
    exportedAt: new Date().toISOString(),
    notebooks: getSavedNotebookLinks(),
    youtubeClientId: getSavedYouTubeClientId(),
    seriesGlossaries: readJson<Record<string, string>>(SERIES_GLOSSARY_STORAGE_KEY, {}),
    a11yPrefs: readJson<Record<string, unknown>>(A11Y_PREFS_STORAGE_KEY, {}),
    youtubeHistory: readJson<unknown[]>(YOUTUBE_HISTORY_STORAGE_KEY, []),
    downloadFolderPrefs: readJson<Record<string, unknown>>(FOLDER_PREFS_STORAGE_KEY, {}),
  };
  return JSON.stringify(backup, null, 2);
}

export function downloadFullBackup(): void {
  const json = exportFullBackupJson();
  const blob = new Blob([json], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const stamp = new Date().toISOString().slice(0, 10);
  a.href = url;
  a.download = `clipcat-backup-${stamp}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function importFullBackupJson(rawText: string): string[] {
  const parsed = JSON.parse(rawText) as Partial<ClipCatBackupFile>;
  if (parsed.app !== "ClipCat AI" && !parsed.notebooks && !parsed.seriesGlossaries) {
    throw new Error("Invalid ClipCat backup JSON file.");
  }
  const applied: string[] = [];
  if (parsed.notebooks) {
    const colab = normalizeNotebookUrl(parsed.notebooks.colab || "") || "";
    const kaggle = normalizeNotebookUrl(parsed.notebooks.kaggle || "") || "";
    const colabCpu = normalizeNotebookUrl(parsed.notebooks.colabCpu || "") || "";
    const kaggleCpu = normalizeNotebookUrl(parsed.notebooks.kaggleCpu || "") || "";
    saveNotebookLinks({ colab, kaggle, colabCpu, kaggleCpu });
    applied.push("Notebook Links");
  }
  if (typeof parsed.youtubeClientId === "string" && parsed.youtubeClientId.trim()) {
    saveYouTubeClientId(parsed.youtubeClientId.trim());
    applied.push("YouTube Client ID");
  }
  if (parsed.seriesGlossaries && typeof parsed.seriesGlossaries === "object") {
    window.localStorage.setItem(SERIES_GLOSSARY_STORAGE_KEY, JSON.stringify(parsed.seriesGlossaries));
    applied.push("Series Glossaries");
  }
  if (parsed.a11yPrefs && typeof parsed.a11yPrefs === "object") {
    window.localStorage.setItem(A11Y_PREFS_STORAGE_KEY, JSON.stringify(parsed.a11yPrefs));
    window.dispatchEvent(new CustomEvent("clipcat:a11y-changed"));
    applied.push("Accessibility Preferences");
  }
  if (Array.isArray(parsed.youtubeHistory)) {
    window.localStorage.setItem(YOUTUBE_HISTORY_STORAGE_KEY, JSON.stringify(parsed.youtubeHistory));
    applied.push("YouTube History");
  }
  if (parsed.downloadFolderPrefs && typeof parsed.downloadFolderPrefs === "object") {
    window.localStorage.setItem(FOLDER_PREFS_STORAGE_KEY, JSON.stringify(parsed.downloadFolderPrefs));
    applied.push("Download Folder Settings");
  }
  return applied;
}
