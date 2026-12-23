"use client";

import React, { forwardRef, useEffect, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import {
  clearTunnelMediaCacheEntry,
  fetchTunnelMediaObjectUrl,
  needsTunnelHeaders,
} from "@/lib/tunnelMedia";

type TunnelVideoProps = React.VideoHTMLAttributes<HTMLVideoElement> & {
  src?: string;
};

/**
 * Drop-in `<video>` replacement that transparently fetches remote tunnel MP4s
 * with ngrok/Pinggy warning-bypass & Bearer auth headers (fixes broken players),
 * while keeping native Range streaming untouched for local PC backends.
 */
export const TunnelVideo = forwardRef<HTMLVideoElement, TunnelVideoProps>(
  function TunnelVideo({ src = "", className = "", onError, ...rest }, ref) {
    const useProxy = needsTunnelHeaders(src);
    const [resolvedSrc, setResolvedSrc] = useState<string>(useProxy ? "" : src);
    const [loading, setLoading] = useState<boolean>(useProxy && Boolean(src));
    const [error, setError] = useState<string | null>(null);
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
      if (!src) {
        setResolvedSrc("");
        setLoading(false);
        setError(null);
        return;
      }
      if (!useProxy) {
        setResolvedSrc(attempt > 0 ? `${src}${src.includes("?") ? "&" : "?"}_r=${attempt}` : src);
        setLoading(false);
        setError(null);
        return;
      }

      let cancelled = false;
      setLoading(true);
      setError(null);

      fetchTunnelMediaObjectUrl(src, {
        expectPrefix: "video/",
        forceReload: attempt > 0,
      })
        .then((objUrl) => {
          if (cancelled) return;
          setResolvedSrc(objUrl);
          setLoading(false);
        })
        .catch((err) => {
          if (cancelled) return;
          setLoading(false);
          setError(err instanceof Error ? err.message : "Could not load video.");
        });

      return () => {
        cancelled = true;
      };
    }, [src, useProxy, attempt]);

    const handleRetry = () => {
      if (src) clearTunnelMediaCacheEntry(src);
      setError(null);
      setAttempt((n) => n + 1);
    };

    if (error) {
      return (
        <div
          className={`${className} min-h-[160px] flex flex-col items-center justify-center gap-2.5 bg-cf-deep/95 border border-dashed border-cf-warn/45 p-4 text-center`}
        >
          <p className="text-xs text-cf-warn max-w-xs leading-snug">{error}</p>
          <button
            type="button"
            onClick={handleRetry}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-accent/45 text-cf-accent text-xs font-semibold cursor-pointer active:scale-95 transition"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Retry Video
          </button>
        </div>
      );
    }

    if (loading || (useProxy && src && !resolvedSrc)) {
      return (
        <div
          className={`${className} min-h-[160px] flex flex-col items-center justify-center gap-2 bg-black/90 text-cf-muted text-xs`}
        >
          <Loader2 className="w-5 h-5 animate-spin text-cf-accent" />
          <span>Loading video from GPU tunnel...</span>
        </div>
      );
    }

    return (
      <video
        ref={ref}
        src={resolvedSrc || undefined}
        className={className}
        onError={(e) => {
          if (useProxy && src) {
            clearTunnelMediaCacheEntry(src);
            setError("Video playback failed. Click Retry to reload from GPU.");
          }
          onError?.(e);
        }}
        {...rest}
      />
    );
  }
);

type TunnelAudioProps = React.AudioHTMLAttributes<HTMLAudioElement> & {
  src?: string;
};

/**
 * Drop-in `<audio>` replacement that transparently attaches ngrok/Pinggy bypass
 * and Bearer auth headers when streaming audio previews from remote tunnels.
 */
export const TunnelAudio = forwardRef<HTMLAudioElement, TunnelAudioProps>(
  function TunnelAudio({ src = "", className = "", onError, ...rest }, ref) {
    const useProxy = needsTunnelHeaders(src);
    const [resolvedSrc, setResolvedSrc] = useState<string>(useProxy ? "" : src);
    const [loading, setLoading] = useState<boolean>(useProxy && Boolean(src));
    const [error, setError] = useState<string | null>(null);
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
      if (!src) {
        setResolvedSrc("");
        setLoading(false);
        setError(null);
        return;
      }
      if (!useProxy) {
        setResolvedSrc(src);
        setLoading(false);
        setError(null);
        return;
      }

      let cancelled = false;
      setLoading(true);
      setError(null);

      fetchTunnelMediaObjectUrl(src, {
        expectPrefix: "audio/",
        forceReload: attempt > 0,
      })
        .then((objUrl) => {
          if (cancelled) return;
          setResolvedSrc(objUrl);
          setLoading(false);
        })
        .catch((err) => {
          if (cancelled) return;
          setLoading(false);
          setError(err instanceof Error ? err.message : "Audio failed to load.");
        });

      return () => {
        cancelled = true;
      };
    }, [src, useProxy, attempt]);

    if (error && src) {
      return (
        <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-cf-deep border border-dashed border-cf-warn/45 text-[11px] text-cf-warn">
          <span className="truncate">{error}</span>
          <button
            type="button"
            onClick={() => {
              clearTunnelMediaCacheEntry(src);
              setError(null);
              setAttempt((n) => n + 1);
            }}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cf-panel border border-cf-accent/45 text-cf-accent font-semibold shrink-0 cursor-pointer"
          >
            <RefreshCw className="w-3 h-3" /> Retry
          </button>
        </div>
      );
    }

    if (loading && !className.includes("hidden")) {
      return (
        <div className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-cf-deep text-[11px] text-cf-muted">
          <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent shrink-0" />
          <span>Loading audio...</span>
        </div>
      );
    }

    return (
      <audio
        ref={ref}
        src={resolvedSrc || undefined}
        className={className}
        onError={(e) => {
          if (useProxy && src) {
            clearTunnelMediaCacheEntry(src);
            setError("Audio playback failed.");
          }
          onError?.(e);
        }}
        {...rest}
      />
    );
  }
);
