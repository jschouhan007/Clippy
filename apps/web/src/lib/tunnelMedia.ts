import { getRemoteBackendConfig } from "@/lib/api";

const MEDIA_BLOB_CACHE = new Map<string, string>();
const MEDIA_IN_FLIGHT = new Map<string, Promise<string>>();

export function needsTunnelHeaders(url: string): boolean {
  if (!url) return false;
  if (url.startsWith("blob:") || url.startsWith("data:")) return false;
  const low = url.toLowerCase();
  if (
    low.includes("ngrok") ||
    low.includes("pinggy") ||
    low.includes(".lhr.life") ||
    low.includes("trycloudflare.com")
  ) {
    return true;
  }
  const remote = getRemoteBackendConfig();
  const base = remote?.url ? remote.url.replace(/\/+$/, "") : "";
  return Boolean(base && url.startsWith(base));
}

export function getTunnelHeaders(url: string): Record<string, string> {
  const headers: Record<string, string> = {};
  const low = url.toLowerCase();
  if (low.includes("ngrok")) headers["ngrok-skip-browser-warning"] = "true";
  if (low.includes("pinggy")) headers["X-Pinggy-No-Screen"] = "true";
  const remote = getRemoteBackendConfig();
  if (remote?.token) headers["Authorization"] = `Bearer ${remote.token}`;
  return headers;
}

export interface FetchTunnelBlobOptions {
  expectPrefix?: "video/" | "audio/" | "image/";
  cache?: RequestCache;
  signal?: AbortSignal;
}

/**
 * Fetch a media file (MP4/WAV/MP3/JPG) with ngrok/Pinggy warning-bypass and Bearer auth headers.
 * Explicitly rejects HTML interstitial pages so the user gets an honest error instead of a broken player.
 */
export async function fetchTunnelBlob(
  url: string,
  opts: FetchTunnelBlobOptions = {}
): Promise<Blob> {
  const headers = needsTunnelHeaders(url) ? getTunnelHeaders(url) : undefined;
  const res = await fetch(url, {
    method: "GET",
    headers,
    cache: opts.cache ?? "no-store",
    signal: opts.signal,
  });

  if (!res.ok) {
    let detail = "";
    try {
      const ct = (res.headers.get("content-type") || "").toLowerCase();
      if (ct.includes("application/json")) {
        const j = (await res.json()) as { detail?: string; error?: string };
        detail = j.detail || j.error || "";
      }
    } catch {
      // ignore non-json body
    }
    throw new Error(detail || `Could not load media file (HTTP ${res.status}).`);
  }

  const ct = (res.headers.get("content-type") || "").toLowerCase();
  if (ct.includes("text/html")) {
    throw new Error(
      "Tunnel returned an HTML warning page instead of the media file. Click Retry or reconnect your GPU tunnel."
    );
  }
  if (opts.expectPrefix && ct && !ct.startsWith(opts.expectPrefix) && !ct.includes("octet-stream")) {
    throw new Error(`Expected ${opts.expectPrefix.slice(0, -1)} file, got ${ct}.`);
  }

  const blob = await res.blob();
  if (blob.size === 0) {
    throw new Error("Server returned an empty file (0 bytes).");
  }
  return blob;
}

/**
 * Cached Blob URL loader for `<video>` / `<audio>` elements when streaming through a remote tunnel.
 * Local URLs (localhost / relative) pass straight through unchanged for native HTTP Range streaming.
 */
export async function fetchTunnelMediaObjectUrl(
  url: string,
  opts: { expectPrefix?: "video/" | "audio/" | "image/"; forceReload?: boolean } = {}
): Promise<string> {
  if (!url || !needsTunnelHeaders(url)) {
    return url;
  }

  if (!opts.forceReload) {
    const cached = MEDIA_BLOB_CACHE.get(url);
    if (cached) return cached;
    const pending = MEDIA_IN_FLIGHT.get(url);
    if (pending) return pending;
  }

  const task = (async () => {
    const fetchUrl = opts.forceReload
      ? `${url}${url.includes("?") ? "&" : "?"}_r=${Date.now()}`
      : url;
    const blob = await fetchTunnelBlob(fetchUrl, {
      expectPrefix: opts.expectPrefix,
      cache: opts.forceReload ? "reload" : "default",
    });
    const objUrl = URL.createObjectURL(blob);
    const prev = MEDIA_BLOB_CACHE.get(url);
    if (prev && prev !== objUrl) {
      URL.revokeObjectURL(prev);
    }
    MEDIA_BLOB_CACHE.set(url, objUrl);
    return objUrl;
  })();

  if (!opts.forceReload) {
    MEDIA_IN_FLIGHT.set(url, task);
  }
  try {
    return await task;
  } finally {
    if (!opts.forceReload && MEDIA_IN_FLIGHT.get(url) === task) {
      MEDIA_IN_FLIGHT.delete(url);
    }
  }
}

export function clearTunnelMediaCacheEntry(url: string): void {
  const prev = MEDIA_BLOB_CACHE.get(url);
  if (prev) {
    URL.revokeObjectURL(prev);
    MEDIA_BLOB_CACHE.delete(url);
  }
}
