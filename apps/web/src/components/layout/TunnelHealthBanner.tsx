"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  RefreshCw,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { getRemoteBackendConfig } from "@/lib/api";
import {
  applySyncPayload,
  ClipCatSyncPayload,
  decodeSyncPayloadFromHash,
  getSavedNotebookLinks,
  probeTunnelHealth,
  TunnelHealthResult,
} from "@/lib/smartConnect";
import { useStudio } from "@/components/providers/StudioProvider";

export const TunnelHealthBanner: React.FC<{
  onOpenDiagnostics?: () => void;
}> = ({ onOpenDiagnostics }) => {
  const { toast } = useStudio();
  const [hasRemote, setHasRemote] = useState(false);
  const [health, setHealth] = useState<TunnelHealthResult | null>(null);
  const [checking, setChecking] = useState(false);
  const [dismissedOffline, setDismissedOffline] = useState(false);
  const [pendingSync, setPendingSync] = useState<ClipCatSyncPayload | null>(null);

  const checkNow = useCallback(async () => {
    const cfg = getRemoteBackendConfig();
    if (!cfg) {
      setHasRemote(false);
      setHealth(null);
      return;
    }
    setHasRemote(true);
    setChecking(true);
    const res = await probeTunnelHealth();
    setHealth(res);
    setChecking(false);
    if (res.online) setDismissedOffline(false);
  }, []);

  // Detect PC -> Phone #clipcat-sync=... hash config transfer on load
  useEffect(() => {
    const parsed = decodeSyncPayloadFromHash(window.location.hash);
    if (parsed) {
      setPendingSync(parsed);
    }
  }, []);

  useEffect(() => {
    checkNow();
    const timer = window.setInterval(checkNow, 45000);
    // Keep Colab / Kaggle tunnel proxy warm while tab is visible
    const keepAliveTimer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      const cfg = getRemoteBackendConfig();
      if (!cfg) return;
      fetch(`${cfg.url}/api/v1/health`, {
        method: "GET",
        headers: { Authorization: `Bearer ${cfg.token}` },
        cache: "no-store",
      }).catch(() => {});
    }, 70000);
    const onChanged = () => checkNow();
    window.addEventListener("clipcat:backend-changed", onChanged);
    return () => {
      window.clearInterval(timer);
      window.clearInterval(keepAliveTimer);
      window.removeEventListener("clipcat:backend-changed", onChanged);
    };
  }, [checkNow]);

  const handleApplySync = () => {
    if (!pendingSync) return;
    const applied = applySyncPayload(pendingSync);
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setPendingSync(null);
    if (applied.length > 0) {
      toast.success(`Imported: ${applied.join(", ")}`);
      checkNow();
    }
  };

  const handleDismissSync = () => {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setPendingSync(null);
  };

  const notebooks = typeof window !== "undefined" ? getSavedNotebookLinks() : { colab: "", kaggle: "" };
  const primaryNotebook = notebooks.colab || notebooks.kaggle;

  return (
    <>
      {pendingSync && (
        <div className="mb-3 p-3 rounded-xl bg-cf-moss/40 border border-cf-accent/50 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 min-w-0">
            <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0" />
            <span className="text-cf-text">
              <strong>Config sync link detected!</strong> Import your saved notebook links
              {pendingSync.remoteUrl ? ", active tunnel" : ""}
              {pendingSync.youtubeClientId ? ", YouTube Client ID" : ""}
              {pendingSync.seriesGlossaries ? ", and character glossaries" : ""} onto this device?
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleApplySync}
              className="px-3 py-1.5 rounded-lg bg-cf-accent text-cf-accent-ink font-semibold cursor-pointer"
            >
              Import Settings
            </button>
            <button
              type="button"
              onClick={handleDismissSync}
              className="px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-muted cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {hasRemote && health && !health.online && !dismissedOffline && (
        <div className="mb-3 px-3.5 py-2.5 rounded-xl bg-cf-warn/12 border border-cf-warn/45 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 min-w-0 text-cf-warn">
            <WifiOff className="w-4 h-4 shrink-0" />
            <span className="truncate">
              <strong>GPU Tunnel offline</strong> ({health.error || "unreachable"}). Restart your
              notebook server or reconnect.
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={checkNow}
              disabled={checking}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel border border-cf-border text-cf-text text-[11px] font-medium cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3 h-3 ${checking ? "animate-spin" : ""}`} /> Retry
            </button>
            {primaryNotebook && (
              <a
                href={primaryNotebook}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel border border-cf-accent/40 text-cf-accent text-[11px] font-medium"
              >
                <ExternalLink className="w-3 h-3" /> Open Notebook
              </a>
            )}
            {onOpenDiagnostics && (
              <button
                type="button"
                onClick={onOpenDiagnostics}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-accent text-cf-accent-ink text-[11px] font-semibold cursor-pointer"
              >
                Reconnect
              </button>
            )}
            <button
              type="button"
              onClick={() => setDismissedOffline(true)}
              className="p-1 text-cf-muted hover:text-cf-text cursor-pointer"
              aria-label="Dismiss tunnel alert"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {hasRemote && health?.online && (
        <div className="mb-2 flex items-center justify-end">
          <button
            type="button"
            onClick={checkNow}
            title="Click to ping active GPU tunnel"
            className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-cf-moss/45 border border-cf-accent/30 text-[10px] font-mono text-cf-accent cursor-pointer"
          >
            <Wifi className="w-3 h-3" />
            <span>
              Tunnel OK · {health.latencyMs}ms
              {health.encoder ? ` · ${health.encoder.replace("h264_", "").toUpperCase()}` : ""}
            </span>
          </button>
        </div>
      )}
    </>
  );
};

export const FriendlyErrorNotice: React.FC<{
  title: string;
  explanation: string;
  actionLabel?: string;
  onAction?: () => void;
}> = ({ title, explanation, actionLabel, onAction }) => (
  <div className="px-3 py-2.5 rounded-xl bg-cf-warn/10 border border-cf-warn/40 text-cf-warn text-[11px] flex items-start justify-between gap-2.5">
    <div className="flex items-start gap-2 min-w-0">
      <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
      <div className="min-w-0">
        <div className="font-semibold">{title}</div>
        <div className="text-cf-muted mt-0.5">{explanation}</div>
      </div>
    </div>
    {actionLabel && onAction && (
      <button
        type="button"
        onClick={onAction}
        className="px-2.5 py-1 rounded-lg bg-cf-panel border border-cf-border text-cf-text text-[10px] font-semibold shrink-0 cursor-pointer hover:border-cf-accent/50"
      >
        {actionLabel}
      </button>
    )}
  </div>
);
