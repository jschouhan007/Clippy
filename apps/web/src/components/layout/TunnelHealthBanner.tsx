"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardPaste,
  ExternalLink,
  Loader2,
  RefreshCw,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import {
  getRemoteBackendConfig,
  setRemoteBackendConfig,
  setUnauthorizedSyncHandler,
  testRemoteBackend,
} from "@/lib/api";
import {
  applySyncPayload,
  ClipCatSyncPayload,
  decodeSyncPayloadFromHash,
  getSavedNotebookLinks,
  parseSmartConnectSnippet,
  probeTunnelHealth,
  TunnelHealthResult,
} from "@/lib/smartConnect";
import { getSavedSyncSecret, pullTunnelFromCloud, pushTunnelToCloud } from "@/lib/cloudSync";
import { useStudio } from "@/components/providers/StudioProvider";

const MAX_FAILS_BEFORE_OFFLINE = 3;

export const TunnelHealthBanner: React.FC<{
  onOpenDiagnostics?: () => void;
}> = ({ onOpenDiagnostics }) => {
  const { toast } = useStudio();
  const [hasRemote, setHasRemote] = useState(false);
  const [health, setHealth] = useState<TunnelHealthResult | null>(null);
  const [showOfflineToast, setShowOfflineToast] = useState(false);
  const [checking, setChecking] = useState(false);
  const [dismissedAt, setDismissedAt] = useState<number>(0);
  const [pendingSync, setPendingSync] = useState<ClipCatSyncPayload | null>(null);
  const [showInlineReconnect, setShowInlineReconnect] = useState(false);
  const [pasteInput, setPasteInput] = useState("");
  const [reconnecting, setReconnecting] = useState(false);

  const failCountRef = useRef<number>(0);
  const wasOfflineRef = useRef<boolean>(false);
  const lastCloudPullRef = useRef<number>(0);

  const tryAutoPullFromCloud = useCallback(
    async (reasonOffline: boolean, bypassCooldown = false) => {
      if (!getSavedSyncSecret()) return false;
      const now = Date.now();
      if (!bypassCooldown && now - lastCloudPullRef.current < 15000) return false;
      lastCloudPullRef.current = now;
      const res = await pullTunnelFromCloud({
        currentOffline: reasonOffline,
        force: bypassCooldown,
      });
      if (res.ok && (res.updatedTunnel || res.updatedSettings.length > 0)) {
        if (res.updatedTunnel) {
          failCountRef.current = 0;
          wasOfflineRef.current = false;
          setShowOfflineToast(false);
        }
        toast.success(`Auto-synced from Vercel: ${res.updatedSettings.join(", ")}`);
        return res.updatedTunnel;
      }
      return false;
    },
    [toast]
  );

  // Silently heal any 401 token mismatch by pulling the latest token pushed by PC/Colab/Kaggle
  useEffect(() => {
    setUnauthorizedSyncHandler(async () => tryAutoPullFromCloud(true, true));
    return () => setUnauthorizedSyncHandler(null);
  }, [tryAutoPullFromCloud]);

  const checkNow = useCallback(
    async (opts?: { manual?: boolean; silent?: boolean }) => {
      const cfg = getRemoteBackendConfig();
      if (!cfg) {
        // Even with no tunnel saved on this phone yet, auto-pull from Vercel cloud sync once!
        if (getSavedSyncSecret()) {
          const pulled = await tryAutoPullFromCloud(true);
          if (!pulled) {
            setHasRemote(false);
            setHealth(null);
            setShowOfflineToast(false);
          }
          return;
        }
        setHasRemote(false);
        setHealth(null);
        setShowOfflineToast(false);
        failCountRef.current = 0;
        wasOfflineRef.current = false;
        return;
      }
      setHasRemote(true);
      if (!opts?.silent) setChecking(true);
      const res = await probeTunnelHealth(15000);
      if (!opts?.silent) setChecking(false);

      if (res.online) {
        const cameBackOnline = wasOfflineRef.current;
        failCountRef.current = 0;
        wasOfflineRef.current = false;
        setHealth(res);
        setShowOfflineToast(false);
        setShowInlineReconnect(false);
        setDismissedAt(0);
        if (cameBackOnline) {
          toast.success(`GPU Tunnel reconnected (${res.latencyMs}ms)! Resuming synced workspace.`);
          window.dispatchEvent(new CustomEvent("clipcat:backend-reconnected"));
        }
        return;
      }

      // Check Vercel cloud sync in case PC (or Colab/Kaggle Cell 5) pushed a newer URL + token!
      if (await tryAutoPullFromCloud(true, res.error === "Token rejected")) {
        return;
      }

      // Token rejected fails immediately — transient timeouts require 3 consecutive misses
      const immediate = res.error === "Token rejected" || opts?.manual;
      failCountRef.current += 1;
      if (immediate || failCountRef.current >= MAX_FAILS_BEFORE_OFFLINE) {
        wasOfflineRef.current = true;
        setHealth(res);
        if (Date.now() - dismissedAt > 90000 || immediate) {
          setShowOfflineToast(true);
        }
      }
    },
    [dismissedAt, toast, tryAutoPullFromCloud]
  );

  // Detect PC -> Phone #clipcat-sync=... hash config transfer on load
  useEffect(() => {
    const parsed = decodeSyncPayloadFromHash(window.location.hash);
    if (parsed) {
      setPendingSync(parsed);
    }
  }, []);

  useEffect(() => {
    void tryAutoPullFromCloud(false, false);
    checkNow({ silent: true });

    // Steady warm keep-alive + health check every 40s (never lets Colab/Cloudflare go cold)
    const timer = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      void checkNow({ silent: true });
    }, 40000);

    // Re-check immediately when returning from another tab/app or regaining internet
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        // Give mobile browser network stack 600ms to wake up cleanly, check cloud sync + tunnel
        window.setTimeout(async () => {
          await tryAutoPullFromCloud(wasOfflineRef.current);
          await checkNow({ silent: true });
        }, 600);
      }
    };
    const onOnline = () => {
      window.setTimeout(() => checkNow({ silent: true }), 800);
    };
    const onChanged = () => {
      failCountRef.current = 0;
      setDismissedAt(0);
      checkNow();
    };

    window.addEventListener("clipcat:backend-changed", onChanged);
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onOnline);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("clipcat:backend-changed", onChanged);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
    };
  }, [checkNow]);

  const handleApplySync = () => {
    if (!pendingSync) return;
    const applied = applySyncPayload(pendingSync);
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setPendingSync(null);
    if (applied.length > 0) {
      toast.success(`Imported: ${applied.join(", ")}`);
      checkNow({ manual: true });
    }
  };

  const handleDismissSync = () => {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setPendingSync(null);
  };

  const handleInlineReconnect = async () => {
    const parsed = parseSmartConnectSnippet(pasteInput);
    const cur = getRemoteBackendConfig();
    const url = parsed?.url || cur?.url || "";
    const token = parsed?.token || cur?.token || "";
    if (!url || !token) {
      toast.error("Paste the Colab/Kaggle Tunnel URL + Access Token first.");
      return;
    }
    setReconnecting(true);
    try {
      const info = await testRemoteBackend({ url, token });
      setRemoteBackendConfig({ url, token });
      if (getSavedSyncSecret()) {
        void pushTunnelToCloud({ url, token });
      }
      failCountRef.current = 0;
      wasOfflineRef.current = false;
      setPasteInput("");
      setShowInlineReconnect(false);
      setShowOfflineToast(false);
      setHealth({ online: true, latencyMs: 100, encoder: info.hw_encoder });
      toast.success(
        `Reconnected to GPU (${info.hw_encoder || "GPU"})! Your cached work stayed intact.`
      );
      window.dispatchEvent(new CustomEvent("clipcat:backend-reconnected"));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not reconnect to tunnel.");
    } finally {
      setReconnecting(false);
    }
  };

  const notebooks =
    typeof window !== "undefined"
      ? getSavedNotebookLinks()
      : { colab: "", kaggle: "", colabCpu: "", kaggleCpu: "" };
  const primaryNotebook =
    notebooks.colab || notebooks.kaggle || notebooks.colabCpu || notebooks.kaggleCpu;

  return (
    <>
      {pendingSync && (
        <div className="mb-3 p-3 rounded-xl bg-cf-moss/45 border border-cf-accent/55 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs shadow-lg">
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

      {/* TRUE FLOATING TOP NOTIFICATION — stays visible everywhere while scrolling */}
      {hasRemote && showOfflineToast && health && !health.online && (
        <div
          role="alert"
          aria-live="assertive"
          className="fixed top-[calc(3.85rem+env(safe-area-inset-top))] md:top-[4.45rem] inset-x-3 z-[90] max-w-2xl mx-auto cf-animate-enter"
        >
          <div className="rounded-2xl bg-[#1a160c]/95 backdrop-blur-2xl border border-amber-400/60 shadow-[0_18px_48px_-12px_rgba(0,0,0,0.85)] p-3 space-y-2.5 text-xs">
            <div className="flex items-start justify-between gap-2.5">
              <div className="flex items-start gap-2 min-w-0 text-amber-200">
                <WifiOff className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                <div className="min-w-0">
                  <div className="font-bold text-amber-100">
                    GPU disconnected — reconnect to resume
                  </div>
                  <div className="text-[11px] text-amber-200/80">
                    {health.error || "Tunnel unreachable"}. Your cached edits &amp; drafts are safely
                    saved on this device.
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  setDismissedAt(Date.now());
                  setShowOfflineToast(false);
                }}
                className="p-1 rounded-full text-amber-200/70 hover:text-white cursor-pointer shrink-0"
                aria-label="Hide reconnect notification temporarily"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => checkNow({ manual: true })}
                disabled={checking}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-text text-[11px] font-medium cursor-pointer disabled:opacity-50"
              >
                <RefreshCw className={`w-3 h-3 ${checking ? "animate-spin" : ""}`} />
                {checking ? "Checking..." : "Retry Now"}
              </button>
              {primaryNotebook && (
                <a
                  href={primaryNotebook}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-accent/40 text-cf-accent text-[11px] font-medium"
                >
                  <ExternalLink className="w-3 h-3" /> Open Notebook
                </a>
              )}
              <button
                type="button"
                onClick={() => setShowInlineReconnect((v) => !v)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-cf-accent text-cf-accent-ink text-[11px] font-bold cursor-pointer"
              >
                <ClipboardPaste className="w-3 h-3" />
                {showInlineReconnect ? "Hide Paste Box" : "Reconnect (Paste URL)"}
              </button>
              {onOpenDiagnostics && (
                <button
                  type="button"
                  onClick={onOpenDiagnostics}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-muted hover:text-cf-text text-[11px] cursor-pointer"
                >
                  Full Settings
                </button>
              )}
            </div>

            {showInlineReconnect && (
              <div className="pt-2 border-t border-amber-400/25 flex flex-col sm:flex-row gap-2">
                <input
                  type="text"
                  value={pasteInput}
                  onChange={(e) => setPasteInput(e.target.value)}
                  placeholder="Paste Cell 5 output (Tunnel URL + Access Token)..."
                  className="flex-1 px-3 py-1.5 rounded-lg bg-cf-deep border border-cf-border text-cf-text text-[11px] focus:outline-none focus:border-cf-accent"
                />
                <button
                  type="button"
                  disabled={reconnecting || !pasteInput.trim()}
                  onClick={handleInlineReconnect}
                  className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent text-cf-accent-ink font-bold text-[11px] cursor-pointer disabled:opacity-50 shrink-0"
                >
                  {reconnecting && <Loader2 className="w-3 h-3 animate-spin" />}
                  Connect Without Reload
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {hasRemote && health?.online && (
        <div className="mb-1.5 flex items-center justify-end">
          <button
            type="button"
            onClick={() => checkNow({ manual: true })}
            title="GPU tunnel healthy — click to ping"
            className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-cf-moss/45 border border-cf-accent/30 text-[10px] font-semibold text-cf-accent cursor-pointer hover:border-cf-accent/60 transition"
          >
            <Wifi className="w-3 h-3" />
            <span>Tunnel Live · {health.latencyMs}ms</span>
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
