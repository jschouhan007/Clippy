"use client";

import React, { useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getRemoteBackendConfig } from "@/lib/api";

// Module-level Blob URL cache so scrolling back & forth is instant (0ms)
const BLOB_CACHE = new Map<string, string>();
// Deduplicate concurrent requests for the same URL (e.g., before/after compare slider)
const IN_FLIGHT = new Map<string, Promise<string>>();

const MAX_CONCURRENT_FETCHES = 3;
const FETCH_TIMEOUT_MS = 15_000;
let activeFetches = 0;
const fetchQueue: Array<() => void> = [];

function runWithLimit<T>(fn: () => Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const start = () => {
      activeFetches += 1;
      fn()
        .then(resolve, reject)
        .finally(() => {
          activeFetches = Math.max(0, activeFetches - 1);
          const next = fetchQueue.shift();
          if (next) next();
        });
    };
    if (activeFetches < MAX_CONCURRENT_FETCHES) {
      start();
    } else {
      fetchQueue.push(start);
    }
  });
}

function needsHeaderFetch(url: string): boolean {
  if (!url) return false;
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

function buildHeaders(url: string): Record<string, string> {
  const headers: Record<string, string> = {};
  const low = url.toLowerCase();
  if (low.includes("ngrok")) headers["ngrok-skip-browser-warning"] = "true";
  if (low.includes("pinggy")) headers["X-Pinggy-No-Screen"] = "true";
  const remote = getRemoteBackendConfig();
  if (remote?.token) headers["Authorization"] = `Bearer ${remote.token}`;
  return headers;
}

async function fetchBlobObjectUrl(src: string, forceReload: boolean): Promise<string> {
  if (!forceReload) {
    const cached = BLOB_CACHE.get(src);
    if (cached) return cached;
    const pending = IN_FLIGHT.get(src);
    if (pending) return pending;
  }

  const task = (async () => {
    const fetchUrl = forceReload ? `${src}${src.includes("?") ? "&" : "?"}_r=${Date.now()}` : src;
    let lastErr: unknown = null;
    for (let retry = 0; retry < 3; retry++) {
      try {
        const blob = await runWithLimit(async () => {
          const controller = new AbortController();
          const timer = window.setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
          try {
            const res = await fetch(fetchUrl, {
              method: "GET",
              headers: buildHeaders(src),
              cache: forceReload || retry > 0 ? "reload" : "default",
              signal: controller.signal,
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const ct = (res.headers.get("content-type") || "").toLowerCase();
            if (!ct.startsWith("image/")) {
              throw new Error(`Expected image, got ${ct || "unknown"}`);
            }
            return await res.blob();
          } finally {
            window.clearTimeout(timer);
          }
        });
        const objUrl = URL.createObjectURL(blob);
        const prev = BLOB_CACHE.get(src);
        if (prev && prev !== objUrl) {
          URL.revokeObjectURL(prev);
        }
        BLOB_CACHE.set(src, objUrl);
        return objUrl;
      } catch (err) {
        lastErr = err;
        if (retry < 2) {
          await new Promise((r) => window.setTimeout(r, 500 * (retry + 1)));
        }
      }
    }
    throw lastErr || new Error("Image fetch failed");
  })();

  if (!forceReload) {
    IN_FLIGHT.set(src, task);
  }
  try {
    return await task;
  } finally {
    if (!forceReload && IN_FLIGHT.get(src) === task) {
      IN_FLIGHT.delete(src);
    }
  }
}

/** Silently warm a tunnel image through the shared header-aware queue & cache. */
export function prefetchTunnelImage(src: string): void {
  if (!src || !needsHeaderFetch(src)) return;
  if (BLOB_CACHE.has(src) || IN_FLIGHT.has(src)) return;
  void fetchBlobObjectUrl(src, false).catch(() => {
    // Non-fatal prefetch failure; visible <TunnelImage> handles retries & UI.
  });
}

export interface TunnelImageProps {
  src: string;
  alt: string;
  className?: string;
  placeholderClassName?: string;
  style?: React.CSSProperties;
  eager?: boolean;
  compact?: boolean;
  fillContainer?: boolean;
  onLoad?: () => void;
  retryLabel?: string;
}

export const TunnelImage: React.FC<TunnelImageProps> = ({
  src,
  alt,
  className = "",
  placeholderClassName,
  style,
  eager = false,
  compact = false,
  fillContainer = false,
  onLoad,
  retryLabel,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const lastSrcRef = useRef(src);
  const [inView, setInView] = useState(eager);
  const [attempt, setAttempt] = useState(0);
  const [resolvedUrl, setResolvedUrl] = useState<string | null>(() => BLOB_CACHE.get(src) || null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  const useProxyFetch = needsHeaderFetch(src);

  // Lazy-start downloads as soon as the panel approaches the viewport
  useEffect(() => {
    if (eager || inView) return;
    const el = containerRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setInView(true);
          io.disconnect();
        }
      },
      { rootMargin: "320px 0px" }
    );
    io.observe(el);
    return () => io.disconnect();
  }, [eager, inView]);

  // Reset attempt counter when src changes so new URLs use cache cleanly
  useEffect(() => {
    if (lastSrcRef.current !== src) {
      lastSrcRef.current = src;
      setAttempt(0);
      if (!eager) setInView(false);
    }
  }, [src, eager]);

  // Sync resolvedUrl when src/attempt changes
  useEffect(() => {
    const cached = BLOB_CACHE.get(src);
    if (cached && attempt === 0) {
      setResolvedUrl(cached);
      setFailed(false);
      setLoading(false);
    } else if (!useProxyFetch) {
      setResolvedUrl(attempt > 0 ? `${src}${src.includes("?") ? "&" : "?"}_r=${attempt}` : src);
      setFailed(false);
      setLoading(false);
    } else {
      setResolvedUrl(null);
      setFailed(false);
    }
  }, [src, useProxyFetch, attempt]);

  // Fetch through concurrency-limited queue with ngrok/Pinggy bypass headers + auto-retry
  useEffect(() => {
    if (!useProxyFetch || !inView || !src) return;
    if (BLOB_CACHE.has(src) && attempt === 0) {
      setResolvedUrl(BLOB_CACHE.get(src)!);
      setFailed(false);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setFailed(false);

    fetchBlobObjectUrl(src, attempt > 0)
      .then((objUrl) => {
        if (cancelled) return;
        setResolvedUrl(objUrl);
        setLoading(false);
        setFailed(false);
      })
      .catch(() => {
        if (cancelled) return;
        setLoading(false);
        setFailed(true);
      });

    return () => {
      cancelled = true;
    };
  }, [useProxyFetch, inView, src, attempt]);

  const handleManualRetry = (e: React.MouseEvent) => {
    e.stopPropagation();
    const prev = BLOB_CACHE.get(src);
    if (prev) {
      URL.revokeObjectURL(prev);
      BLOB_CACHE.delete(src);
    }
    setFailed(false);
    setInView(true);
    setAttempt((n) => n + 1);
  };

  if (failed) {
    if (compact) {
      return (
        <div
          ref={containerRef}
          className={
            placeholderClassName ||
            `${className} flex items-center justify-center bg-cf-deep/90 border border-dashed border-cf-warn/55`
          }
          title={retryLabel || `${alt} didn't load — click to retry`}
        >
          <button
            type="button"
            onClick={handleManualRetry}
            aria-label={`Retry ${alt}`}
            className="w-full h-full flex items-center justify-center text-cf-warn hover:text-cf-accent cursor-pointer active:scale-95 transition"
          >
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      );
    }
    return (
      <div
        ref={containerRef}
        className={
          placeholderClassName ||
          `${fillContainer ? "w-full h-full" : "w-full min-h-[140px]"} flex flex-col items-center justify-center gap-2 bg-cf-deep/90 border border-dashed border-cf-warn/45 text-cf-muted p-3 text-center`
        }
      >
        <span className="text-[11px] font-medium text-cf-warn truncate max-w-full">
          {retryLabel || `${alt} didn't load`}
        </span>
        <button
          type="button"
          onClick={handleManualRetry}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-accent/45 text-cf-accent text-[11px] font-semibold cursor-pointer active:scale-95 transition"
        >
          <RefreshCw className="w-3 h-3" /> Retry
        </button>
      </div>
    );
  }

  if (!resolvedUrl) {
    if (compact) {
      return (
        <div
          ref={containerRef}
          className={
            placeholderClassName ||
            `${className} bg-neutral-900/90 flex items-center justify-center ${
              loading ? "animate-pulse" : ""
            }`
          }
          aria-label={`Loading ${alt}`}
        />
      );
    }
    return (
      <div
        ref={containerRef}
        className={
          placeholderClassName ||
          `${fillContainer ? "w-full h-full" : "w-full min-h-[180px]"} bg-gradient-to-b from-neutral-900/90 to-neutral-950/95 flex items-center justify-center text-[10px] font-mono text-cf-dim ${
            loading ? "animate-pulse" : ""
          }`
        }
      >
        {loading ? `Loading ${alt}...` : alt}
      </div>
    );
  }

  return (
    <img
      src={resolvedUrl}
      alt={alt}
      style={style}
      onLoad={onLoad}
      onError={() => {
        const prev = BLOB_CACHE.get(src);
        if (prev && prev === resolvedUrl) {
          URL.revokeObjectURL(prev);
          BLOB_CACHE.delete(src);
        }
        setFailed(true);
      }}
      decoding="async"
      className={className}
    />
  );
};
