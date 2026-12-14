"use client";

import { useEffect, useRef, useState } from "react";

/** Format seconds into human-readable duration (e.g. "42s", "2m 15s", "1h 05m"). */
export function formatDurationHuman(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const remS = s % 60;
  if (m < 60) return `${m}m ${remS.toString().padStart(2, "0")}s`;
  const h = Math.floor(m / 60);
  const remM = m % 60;
  return `${h}h ${remM.toString().padStart(2, "0")}m`;
}

function parseUtcTimestampMs(iso?: string | null): number | null {
  if (!iso) return null;
  const trimmed = iso.trim();
  if (!trimmed) return null;
  // Backend stores naive UTC ISO strings without trailing 'Z'
  const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  const normalized = hasTz ? trimmed : `${trimmed}Z`;
  const ms = Date.parse(normalized);
  return Number.isFinite(ms) ? ms : null;
}

export interface EtaState {
  elapsedText: string;
  etaText: string;
  remainingSeconds: number | null;
}

/**
 * Live 1 Hz estimated-time-remaining hook for active background jobs & imports.
 * Uses anchored UTC `created_at` (with local fallback) and smooths ETA across polls
 * so the countdown ticks down cleanly without jumping wildly.
 */
export function useProgressEta(
  taskKey: string | null | undefined,
  active: boolean,
  progress: number | null | undefined,
  createdAt?: string | null
): EtaState {
  const trackerRef = useRef<{
    key: string;
    startMs: number;
    anchorProgress: number;
    anchorMs: number;
    estTotalMs: number | null;
  } | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    if (!active || !taskKey) {
      trackerRef.current = null;
      return;
    }

    const now = Date.now();
    setNowMs(now);
    const p = Math.max(0, Math.min(1, Number(progress ?? 0)));

    let startMs = now;
    const parsedCreated = parseUtcTimestampMs(createdAt);
    if (parsedCreated !== null && parsedCreated <= now && now - parsedCreated < 6 * 3600 * 1000) {
      startMs = parsedCreated;
    }

    const prev = trackerRef.current;
    if (!prev || prev.key !== taskKey) {
      trackerRef.current = {
        key: taskKey,
        startMs,
        anchorProgress: p,
        anchorMs: now,
        estTotalMs: p >= 0.03 ? (now - startMs) / p : null,
      };
    } else if (p > prev.anchorProgress + 0.002) {
      const elapsed = Math.max(1000, now - prev.startMs);
      const impliedTotal = elapsed / p;
      // Smooth estimate changes with EMA so stage switches stay steady
      prev.estTotalMs =
        prev.estTotalMs === null
          ? impliedTotal
          : prev.estTotalMs * 0.45 + impliedTotal * 0.55;
      prev.anchorProgress = p;
      prev.anchorMs = now;
    }

    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, [taskKey, active, progress, createdAt]);

  if (!active || !taskKey) {
    return { elapsedText: "", etaText: "", remainingSeconds: null };
  }

  const p = Math.max(0, Math.min(1, Number(progress ?? 0)));
  const tr = trackerRef.current;
  const elapsedMs = Math.max(0, nowMs - (tr?.startMs ?? nowMs));
  const elapsedText = `Elapsed ${formatDurationHuman(elapsedMs / 1000)}`;

  if (p >= 0.98) {
    return { elapsedText, etaText: "Finalizing (< 5s)", remainingSeconds: 3 };
  }

  if (p < 0.03) {
    return { elapsedText, etaText: "Estimating time remaining...", remainingSeconds: null };
  }

  const estTotalMs = tr?.estTotalMs ?? elapsedMs / p;
  let remSec = Math.max(1, Math.round((estTotalMs - elapsedMs) / 1000));
  // If an individual step is taking longer than initial rate predicted, gently hold at >= 5s
  if (estTotalMs <= elapsedMs && p < 0.95) {
    remSec = Math.max(5, Math.round((elapsedMs / p - elapsedMs) / 1000));
  }

  return {
    elapsedText,
    etaText: `Est. ${formatDurationHuman(remSec)} left`,
    remainingSeconds: remSec,
  };
}
