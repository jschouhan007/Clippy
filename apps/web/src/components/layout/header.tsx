"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import React, { useEffect, useState } from "react";
import {
  Sparkles,
  Video,
  BarChart3,
  Palette,
  Cpu,
  Zap,
  Sun,
  Moon,
  Plus,
  X,
  CheckCircle2,
  AlertCircle,
  HardDrive,
  Mic,
  ScanFace,
  ShieldCheck,
  BookOpen,
  Cloud,
  KeyRound,
  RotateCcw,
  ExternalLink,
  Pencil,
  Save,
  Search,
  ClipboardPaste,
  Share2,
  FolderTree,
  Download,
  Upload,
  Contrast,
  Keyboard,
  Trash2,
} from "lucide-react";
import { CommandPalette } from "@/components/layout/CommandPalette";
import { TunnelHealthBanner } from "@/components/layout/TunnelHealthBanner";
import { ShortcutCheatSheetModal } from "@/components/layout/ShortcutCheatSheetModal";
import { DownloadFolderModal } from "@/components/studio/DownloadFolderModal";
import { QrCodeSvg } from "@/components/ui/QrCodeSvg";
import { BrandKit, getBrandKit, saveBrandKit } from "@/lib/brandKit";
import {
  buildSyncShareUrl,
  downloadFullBackup,
  getSavedNotebookLinks,
  importFullBackupJson,
  normalizeNotebookUrl,
  parseSmartConnectSnippet,
  SavedNotebookLinks,
  saveNotebookLinks,
} from "@/lib/smartConnect";
import {
  CloudSyncMeta,
  CloudSyncProbe,
  collectLocalSettingsBundle,
  getCloudSyncMeta,
  getSavedSyncSecret,
  probeCloudSyncServer,
  pullTunnelFromCloud,
  pushTunnelToCloud,
  saveSyncSecret,
  scheduleCloudSyncPush,
} from "@/lib/cloudSync";
import { applyA11yPrefsToDom, getA11yPrefs, saveA11yPrefs } from "@/lib/a11yPrefs";
import { getDownloadFolderPrefs } from "@/lib/clipFolderStorage";
import {
  api,
  clearRemoteBackendConfig,
  getRemoteBackendConfig,
  RemoteBackendConfig,
  setRemoteBackendConfig,
  testRemoteBackend,
} from "@/lib/api";
import { ProviderStatus } from "@/types";
import { useStudio } from "@/components/providers/StudioProvider";

export const Header: React.FC = () => {
  const pathname = usePathname();
  const { theme, toggleTheme } = useStudio();
  const [status, setStatus] = useState<ProviderStatus | null>(null);
  const [showDiag, setShowDiag] = useState(false);
  const [diag, setDiag] = useState<Record<string, unknown> | null>(null);
  const [transCap, setTransCap] = useState<{
    argos_installed: boolean;
    installed_pairs: string[];
    llm_available: boolean;
  } | null>(null);
  const [diagError, setDiagError] = useState<string | null>(null);
  const [remoteConfig, setRemoteConfigState] = useState<RemoteBackendConfig | null>(null);
  const [colabUrl, setColabUrl] = useState("");
  const [colabToken, setColabToken] = useState("");
  const [colabBusy, setColabBusy] = useState(false);
  const [colabMessage, setColabMessage] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [savedNotebooks, setSavedNotebooks] = useState<SavedNotebookLinks>({
    colab: "",
    kaggle: "",
    colabCpu: "",
    kaggleCpu: "",
  });
  const [colabNotebookInput, setColabNotebookInput] = useState("");
  const [kaggleNotebookInput, setKaggleNotebookInput] = useState("");
  const [colabCpuNotebookInput, setColabCpuNotebookInput] = useState("");
  const [kaggleCpuNotebookInput, setKaggleCpuNotebookInput] = useState("");
  const [editingNotebooks, setEditingNotebooks] = useState(true);
  const [notebookFeedback, setNotebookFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [showPalette, setShowPalette] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [showFolderModal, setShowFolderModal] = useState(false);
  const [cacheStats, setCacheStats] = useState<{ temp_bytes: number; temp_files: number; picker_prep_bytes: number; cache_bytes: number } | null>(null);
  const [cleaningCache, setCleaningCache] = useState(false);
  const [brandKit, setBrandKit] = useState<BrandKit>(() => getBrandKit());
  const [smartPasteText, setSmartPasteText] = useState("");
  const [syncIncludeToken, setSyncIncludeToken] = useState(false);
  const [showSyncQr, setShowSyncQr] = useState(false);
  const [syncFeedback, setSyncFeedback] = useState<string | null>(null);
  const [syncSecretInput, setSyncSecretInput] = useState("");
  const [syncSavedSecret, setSyncSavedSecret] = useState("");
  const [syncMeta, setSyncMeta] = useState<CloudSyncMeta | null>(null);
  const [syncProbe, setSyncProbe] = useState<CloudSyncProbe | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncStatusMsg, setSyncStatusMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [highContrast, setHighContrast] = useState(false);
  const [reduceMotion, setReduceMotion] = useState(false);
  const [folderLabel, setFolderLabel] = useState<string | null>(null);
  const backupInputRef = React.useRef<HTMLInputElement | null>(null);

  const refreshSystemStatus = () => {
    setRemoteConfigState(getRemoteBackendConfig());
    api
      .getProviderStatus()
      .then((s) => {
        setStatus(s);
        setDiagError(null);
      })
      .catch(() => {
        setStatus(null);
      });
  };

  useEffect(() => {
    const saved = getRemoteBackendConfig();
    setRemoteConfigState(saved);
    if (saved) {
      setColabUrl(saved.url);
      setColabToken(saved.token);
    }
    const loadedLinks = getSavedNotebookLinks();
    setSavedNotebooks(loadedLinks);
    setColabNotebookInput(loadedLinks.colab);
    setKaggleNotebookInput(loadedLinks.kaggle);
    setColabCpuNotebookInput(loadedLinks.colabCpu);
    setKaggleCpuNotebookInput(loadedLinks.kaggleCpu);
    if (loadedLinks.colab || loadedLinks.kaggle || loadedLinks.colabCpu || loadedLinks.kaggleCpu) {
      setEditingNotebooks(false);
    }
    const a11y = getA11yPrefs();
    setHighContrast(a11y.highContrast);
    setReduceMotion(a11y.reduceMotion);
    applyA11yPrefsToDom(a11y);
    const fPrefs = getDownloadFolderPrefs();
    setFolderLabel(fPrefs?.configured ? `${fPrefs.rootFolderName} (Studio 1/2/3)` : null);
    const savedSec = getSavedSyncSecret();
    setSyncSavedSecret(savedSec);
    setSyncSecretInput(savedSec);
    setSyncMeta(getCloudSyncMeta());
    void probeCloudSyncServer().then(setSyncProbe);
    const onSyncMeta = () => setSyncMeta(getCloudSyncMeta());
    window.addEventListener("clipcat:sync-meta-changed", onSyncMeta);
    refreshSystemStatus();
    const onChanged = () => {
      const latest = getRemoteBackendConfig();
      if (latest) {
        setColabUrl(latest.url);
        setColabToken(latest.token);
      }
      refreshSystemStatus();
    };
    const onA11yChanged = () => {
      const next = getA11yPrefs();
      setHighContrast(next.highContrast);
      setReduceMotion(next.reduceMotion);
      applyA11yPrefsToDom(next);
      scheduleCloudSyncPush({ a11yPrefs: next });
    };
    const onNotebooksChanged = () => {
      const next = getSavedNotebookLinks();
      setSavedNotebooks(next);
      setColabNotebookInput(next.colab);
      setKaggleNotebookInput(next.kaggle);
      setColabCpuNotebookInput(next.colabCpu);
      setKaggleCpuNotebookInput(next.kaggleCpu);
      if (next.colab || next.kaggle || next.colabCpu || next.kaggleCpu) setEditingNotebooks(false);
    };
    const onBrandKitChanged = () => {
      const next = getBrandKit();
      setBrandKit(next);
      scheduleCloudSyncPush({ brandKit: next });
    };
    const onYoutubeClientIdChanged = () => {
      const bundle = collectLocalSettingsBundle();
      scheduleCloudSyncPush({ youtubeClientId: bundle.youtubeClientId || "" });
    };
    const onYoutubeHistoryChanged = () => {
      const bundle = collectLocalSettingsBundle();
      scheduleCloudSyncPush({
        youtubeHistory: bundle.youtubeHistory,
        youtubeQuota: bundle.youtubeQuota,
      });
    };
    const onGlossaryChanged = () => {
      const bundle = collectLocalSettingsBundle();
      if (bundle.seriesGlossaries) {
        scheduleCloudSyncPush({ seriesGlossaries: bundle.seriesGlossaries });
      }
    };
    const onFolderChanged = () => {
      const next = getDownloadFolderPrefs();
      setFolderLabel(next?.configured ? `${next.rootFolderName} (Studio 1/2/3)` : null);
    };
    const onGlobalKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setShowPalette((prev) => !prev);
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (e.key === "?" && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        setShowShortcuts((prev) => !prev);
      }
    };
    window.addEventListener("clipcat:backend-changed", onChanged);
    window.addEventListener("clipcat:a11y-changed", onA11yChanged);
    window.addEventListener("clipcat:notebooks-changed", onNotebooksChanged);
    window.addEventListener("clipcat:brand-kit-changed", onBrandKitChanged);
    window.addEventListener("clipcat:youtube-client-id-changed", onYoutubeClientIdChanged);
    window.addEventListener("clipcat:youtube-history-changed", onYoutubeHistoryChanged);
    window.addEventListener("clipcat:glossary-changed", onGlossaryChanged);
    window.addEventListener("clipcat:folder-prefs-changed", onFolderChanged);
    window.addEventListener("keydown", onGlobalKey);
    return () => {
      window.removeEventListener("clipcat:backend-changed", onChanged);
      window.removeEventListener("clipcat:a11y-changed", onA11yChanged);
      window.removeEventListener("clipcat:notebooks-changed", onNotebooksChanged);
      window.removeEventListener("clipcat:brand-kit-changed", onBrandKitChanged);
      window.removeEventListener("clipcat:youtube-client-id-changed", onYoutubeClientIdChanged);
      window.removeEventListener("clipcat:youtube-history-changed", onYoutubeHistoryChanged);
      window.removeEventListener("clipcat:glossary-changed", onGlossaryChanged);
      window.removeEventListener("clipcat:folder-prefs-changed", onFolderChanged);
      window.removeEventListener("clipcat:sync-meta-changed", onSyncMeta);
      window.removeEventListener("keydown", onGlobalKey);
    };
  }, []);

  useEffect(() => {
    if (!showDiag) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setShowDiag(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showDiag]);

  const openDiagnostics = async () => {
    setShowDiag(true);
    setDiagError(null);
    const [d, t, cs] = await Promise.all([
      api.getDiagnostics().catch((err: unknown) => {
        setDiagError(err instanceof Error ? err.message : "Backend unreachable");
        return null;
      }),
      api.getTranslationStatus().catch(() => null),
      api.getSystemCacheStats().catch(() => null),
    ]);
    if (d) setDiag(d);
    else setDiag(null);
    if (t) setTransCap(t);
    if (cs) setCacheStats(cs);
  };

  const handleTestColab = async () => {
    setColabBusy(true);
    setColabMessage(null);
    try {
      const info = await testRemoteBackend({ url: colabUrl, token: colabToken });
      setColabMessage({
        kind: "ok",
        text: `Connected! Encoder: ${info.hw_encoder || "CPU"} · CUDA ONNX: ${
          info.cuda_available ? "YES" : "NO"
        } · Whisper: ${info.whisper_device || "cpu"}`,
      });
    } catch (err) {
      setColabMessage({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to connect to Colab backend.",
      });
    } finally {
      setColabBusy(false);
    }
  };

  const handleConnectColab = async () => {
    setColabBusy(true);
    setColabMessage(null);
    try {
      const info = await testRemoteBackend({ url: colabUrl, token: colabToken });
      const saved = setRemoteBackendConfig({ url: colabUrl, token: colabToken });
      setRemoteConfigState(saved);
      setStatus(info);
      let cloudSuffix = "";
      if (saved && getSavedSyncSecret()) {
        const pushRes = await pushTunnelToCloud({
          url: saved.url,
          token: saved.token,
          includeAllLocalSettings: true,
        });
        cloudSuffix = pushRes.ok
          ? " · Auto-synced all settings to Vercel & Phone!"
          : ` · Cloud sync skipped: ${pushRes.error}`;
      }
      setColabMessage({
        kind: "ok",
        text: `Colab T4 connected (${info.hw_encoder || "GPU"})! Your studio edits & cached data stayed intact.${cloudSuffix}`,
      });
      // Notify open studios to re-sync seamlessly WITHOUT wiping state via full page reload
      window.dispatchEvent(new CustomEvent("clipcat:backend-reconnected"));
      window.setTimeout(() => setShowDiag(false), 650);
    } catch (err) {
      setColabMessage({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to connect to Colab backend.",
      });
    } finally {
      setColabBusy(false);
    }
  };

  const handleDisconnectColab = () => {
    clearRemoteBackendConfig();
    setRemoteConfigState(null);
    setColabUrl("");
    setColabToken("");
    setColabMessage({ kind: "ok", text: "Switched back to 100% Local backend. Reloading..." });
    window.setTimeout(() => window.location.reload(), 350);
  };

  const handleSaveNotebooks = () => {
    const colab = normalizeNotebookUrl(colabNotebookInput);
    const kaggle = normalizeNotebookUrl(kaggleNotebookInput);
    const colabCpu = normalizeNotebookUrl(colabCpuNotebookInput);
    const kaggleCpu = normalizeNotebookUrl(kaggleCpuNotebookInput);
    if (colab === null) {
      setNotebookFeedback({ kind: "err", text: "Enter a valid http(s) Google Colab T4 notebook link." });
      return;
    }
    if (kaggle === null) {
      setNotebookFeedback({ kind: "err", text: "Enter a valid http(s) Kaggle T4 notebook link." });
      return;
    }
    if (colabCpu === null) {
      setNotebookFeedback({ kind: "err", text: "Enter a valid http(s) CPU Colab notebook link." });
      return;
    }
    if (kaggleCpu === null) {
      setNotebookFeedback({ kind: "err", text: "Enter a valid http(s) CPU Kaggle notebook link." });
      return;
    }
    const next: SavedNotebookLinks = { colab, kaggle, colabCpu, kaggleCpu };
    try {
      saveNotebookLinks(next);
    } catch {
      setNotebookFeedback({ kind: "err", text: "Could not save links in browser storage." });
      return;
    }
    setSavedNotebooks(next);
    setColabNotebookInput(colab);
    setKaggleNotebookInput(kaggle);
    setColabCpuNotebookInput(colabCpu);
    setKaggleCpuNotebookInput(kaggleCpu);
    setEditingNotebooks(!(colab || kaggle || colabCpu || kaggleCpu));
    if (getSavedSyncSecret()) {
      void pushTunnelToCloud({ notebooks: next });
    }
    setNotebookFeedback({
      kind: "ok",
      text:
        colab || kaggle || colabCpu || kaggleCpu
          ? "Notebook links saved & synced across devices."
          : "Cleared saved notebook links.",
    });
  };

  const handleSaveAndSyncNow = async () => {
    const clean = syncSecretInput.trim();
    saveSyncSecret(clean);
    setSyncSavedSecret(clean);
    setSyncStatusMsg(null);
    if (!clean) {
      setSyncStatusMsg({ kind: "ok", text: "Auto cloud sync disabled on this device." });
      return;
    }
    setSyncBusy(true);
    try {
      const probe = await probeCloudSyncServer();
      setSyncProbe(probe);
      if (!probe.configured) {
        setSyncStatusMsg({
          kind: "err",
          text: !probe.secretConfigured
            ? "Vercel needs CLIPCAT_SYNC_SECRET (or SEND_TO_PHONE_SECRET) env var."
            : "Connect a free Vercel Blob store to this project (Vercel → Storage → Blob → Connect).",
        });
        return;
      }
      const curRemote = getRemoteBackendConfig();
      let localAlive = false;
      if (curRemote?.url && curRemote?.token) {
        try {
          await testRemoteBackend({ url: curRemote.url, token: curRemote.token });
          localAlive = true;
        } catch {
          localAlive = false;
        }
      }

      if (localAlive && curRemote?.url && curRemote?.token) {
        const pushRes = await pushTunnelToCloud({
          url: curRemote.url,
          token: curRemote.token,
          notebooks: savedNotebooks,
          includeAllLocalSettings: true,
          secretOverride: clean,
        });
        if (!pushRes.ok) {
          setSyncStatusMsg({ kind: "err", text: pushRes.error || "Sync push failed." });
          return;
        }
        setSyncStatusMsg({
          kind: "ok",
          text: "Synced live URL, token, notebooks, YouTube ID, Brand Kit & glossaries to Vercel!",
        });
      } else {
        const pullRes = await pullTunnelFromCloud({ force: true, secretOverride: clean });
        if (!pullRes.ok) {
          setSyncStatusMsg({ kind: "err", text: pullRes.error || "Sync pull failed." });
          return;
        }
        if (pullRes.updatedTunnel && pullRes.state?.url && pullRes.state?.token) {
          setColabUrl(pullRes.state.url);
          setColabToken(pullRes.state.token);
          refreshSystemStatus();
          setSyncStatusMsg({
            kind: "ok",
            text: `Pulled & synced (${pullRes.updatedSettings.join(", ") || "all settings"}) from Vercel!`,
          });
        } else if (pullRes.updatedSettings.length > 0) {
          setSyncStatusMsg({
            kind: "ok",
            text: `Synced ${pullRes.updatedSettings.join(", ")} from Vercel!`,
          });
        } else {
          // Push local notebooks/YouTube/BrandKit even when tunnel isn't running yet
          const pushRes = await pushTunnelToCloud({
            includeAllLocalSettings: true,
            secretOverride: clean,
          });
          setSyncStatusMsg({
            kind: pushRes.ok ? "ok" : "err",
            text: pushRes.ok
              ? "Synced notebook links, YouTube ID, Brand Kit & glossaries to Vercel!"
              : pushRes.error || "Sync failed.",
          });
        }
      }
    } finally {
      setSyncBusy(false);
    }
  };

  const handlePullCloudNow = async () => {
    setSyncBusy(true);
    setSyncStatusMsg(null);
    try {
      const res = await pullTunnelFromCloud({ force: true });
      if (!res.ok) {
        setSyncStatusMsg({ kind: "err", text: res.error || "Sync pull failed." });
        return;
      }
      if (res.updatedTunnel && res.state?.url && res.state?.token) {
        setColabUrl(res.state.url);
        setColabToken(res.state.token);
        refreshSystemStatus();
      }
      setSyncStatusMsg({
        kind: "ok",
        text:
          res.updatedSettings.length > 0
            ? `Synced from Vercel: ${res.updatedSettings.join(", ")}.`
            : "Already up to date across all settings & credentials.",
      });
    } finally {
      setSyncBusy(false);
    }
  };

  const handleSmartPasteApply = (raw: string) => {
    setSmartPasteText(raw);
    const parsed = parseSmartConnectSnippet(raw);
    if (!parsed) return;
    if (parsed.url) setColabUrl(parsed.url);
    if (parsed.token) setColabToken(parsed.token);
    setColabMessage({
      kind: "ok",
      text: `Parsed ${parsed.url ? "Tunnel URL" : ""}${parsed.url && parsed.token ? " + " : ""}${
        parsed.token ? "Access Token" : ""
      }. Click Connect Colab T4 to activate.`,
    });
  };

  const handleCopyPhoneSyncLink = async () => {
    try {
      const link = buildSyncShareUrl({ includeToken: syncIncludeToken });
      await navigator.clipboard.writeText(link);
      setSyncFeedback("Copied PC → Phone sync link! Open it on your phone to import all settings.");
    } catch {
      setSyncFeedback("Could not copy link. Check clipboard permission.");
    }
  };

  const handleImportBackupFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      const applied = importFullBackupJson(text);
      setSyncFeedback(`Restored: ${applied.join(", ") || "settings"}.`);
    } catch (err) {
      setSyncFeedback(err instanceof Error ? err.message : "Invalid backup file.");
    }
  };

  const handleEditNotebooks = () => {
    setColabNotebookInput(savedNotebooks.colab);
    setKaggleNotebookInput(savedNotebooks.kaggle);
    setColabCpuNotebookInput(savedNotebooks.colabCpu);
    setKaggleCpuNotebookInput(savedNotebooks.kaggleCpu);
    setEditingNotebooks(true);
    setNotebookFeedback(null);
  };

  const isNavActive = (href: string) =>
    href === "/"
      ? pathname === "/" ||
        pathname === "/studio" ||
        (pathname?.startsWith("/projects") &&
          !pathname?.includes("/studio-2") &&
          !pathname?.startsWith("/projects/new"))
      : href === "/studio-2"
      ? pathname === "/studio-2" || Boolean(pathname?.includes("/studio-2"))
      : href === "/studio-3"
      ? pathname === "/studio-3" || Boolean(pathname?.startsWith("/studio-3/"))
      : Boolean(pathname?.startsWith(href));

  const navLink = (
    href: string,
    label: string,
    Icon: React.ComponentType<{ className?: string }>
  ) => {
    const active = isNavActive(href);
    return (
      <Link
        href={href}
        className={`flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs sm:text-[13px] font-medium transition-all duration-150 ${
          active
            ? "bg-cf-raised text-cf-accent border border-cf-accent/40 shadow-[0_0_16px_-6px_rgb(var(--cf-accent)/0.45)] font-semibold"
            : "border border-transparent text-cf-muted hover:text-cf-text hover:bg-cf-raised/60"
        }`}
      >
        <Icon className="w-3.5 h-3.5 shrink-0" />
        <span className="hidden md:inline">{label}</span>
      </Link>
    );
  };

  const mobileTabLink = (
    href: string,
    label: string,
    Icon: React.ComponentType<{ className?: string }>
  ) => {
    const active = isNavActive(href);
    return (
      <Link
        href={href}
        className={`relative flex flex-col items-center justify-center gap-0.5 py-2 px-1 rounded-xl text-[10px] font-semibold transition-all min-w-0 ${
          active
            ? "text-cf-accent bg-cf-moss/65"
            : "text-cf-muted hover:text-cf-text"
        }`}
      >
        {active && (
          <span
            aria-hidden="true"
            className="absolute top-0.5 w-5 h-0.5 rounded-full bg-cf-accent shadow-[0_0_8px_rgb(var(--cf-accent))]"
          />
        )}
        <Icon className={`w-4 h-4 shrink-0 ${active ? "text-cf-accent" : ""}`} />
        <span className="truncate max-w-full leading-tight">{label}</span>
      </Link>
    );
  };

  const isHybrid = status?.active_tier === "hybrid" && !status.local_only;
  const isRemoteColab = Boolean(remoteConfig || status?.remote_mode);

  return (
    <>
      <header className="border-b border-cf-border/75 bg-cf-bg/80 backdrop-blur-2xl sticky top-0 z-50 pt-[env(safe-area-inset-top)] shadow-[0_8px_28px_-20px_rgba(0,0,0,0.85)]">
        <div className="max-w-[1440px] mx-auto px-3 sm:px-6 lg:px-8 h-14 md:h-16 flex items-center justify-between gap-2 md:gap-4">
          <div className="flex items-center gap-3 md:gap-4 lg:gap-6 min-w-0">
            <Link href="/" className="flex items-center gap-2 sm:gap-2.5 group shrink-0">
              <div className="w-8 h-8 md:w-9 md:h-9 rounded-xl bg-gradient-to-br from-cf-moss to-cf-raised border border-cf-accent/45 flex items-center justify-center transition-all duration-200 group-hover:border-cf-accent/80 group-hover:shadow-[0_0_20px_-6px_rgb(var(--cf-accent)/0.6)]">
                <Sparkles className="w-4 h-4 text-cf-accent" />
              </div>
              <div className="leading-none flex flex-col gap-0.5">
                <div className="flex items-center gap-1.5">
                  <span className="font-bold text-base sm:text-[17px] tracking-[-0.03em] text-cf-text">
                    ClipCat
                  </span>
                  <span className="font-mono text-[9px] sm:text-[10px] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded-md bg-cf-moss border border-cf-accent/35 text-cf-accent">
                    {isRemoteColab ? "COLAB T4" : isHybrid ? "HYBRID AI" : "OFFLINE"}
                  </span>
                </div>
                <span className="text-[10px] font-mono text-cf-dim hidden sm:block">
                  {isRemoteColab ? "Cloud T4 GPU + Local UI" : "Local-First Shorts Studio"}
                </span>
              </div>
            </Link>

            <nav className="hidden md:flex items-center gap-1 p-1 rounded-full bg-cf-panel/80 border border-cf-border/80">
              {navLink("/", "Studio 1", Video)}
              {navLink("/studio-2", "Studio 2", Mic)}
              {navLink("/studio-3", "Studio 3", BookOpen)}
              {navLink("/face-trainer", "Face Trainer", ScanFace)}
              {navLink("/presets", "Presets", Palette)}
              {navLink("/analytics", "Analytics", BarChart3)}
            </nav>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={openDiagnostics}
              className={`inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-full text-[11px] font-mono border transition-all cursor-pointer ${
                isRemoteColab
                  ? "bg-cf-moss/90 border-cf-accent/50 text-cf-accent hover:border-cf-accent"
                  : "bg-cf-panel/90 border-cf-border/90 text-cf-muted hover:text-cf-text hover:border-cf-accent/40"
              }`}
              title="Configure Colab T4 GPU backend or inspect local hardware & AI providers"
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  isRemoteColab || isHybrid
                    ? "bg-cf-accent shadow-[0_0_8px_rgb(var(--cf-accent))]"
                    : "bg-emerald-400"
                }`}
              />
              {isRemoteColab ? (
                <Cloud className="w-3 h-3 text-cf-accent" />
              ) : (
                <HardDrive className="w-3 h-3 text-cf-accent" />
              )}
              <span className="hidden sm:inline">
                {isRemoteColab ? "Colab T4 GPU" : isHybrid ? "Hybrid Cloud+Local" : "100% Local"}
              </span>
            </button>

            {status && (
              <button
                type="button"
                onClick={openDiagnostics}
                title={`Encoder: ${status.hw_encoder || "libx264"} | Decoder: ${
                  status.hw_decoder || "CPU"
                } | CPU Cap: ${status.cpu_thread_budget || 4} threads | Click for Engine Diagnostics`}
                className={`hidden md:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-[11px] font-mono tabular-nums font-medium border cursor-pointer transition-all ${
                  status.gpu_accelerated
                    ? "bg-cf-moss/90 text-cf-accent border-cf-accent/40 hover:border-cf-accent/70 shadow-sm"
                    : "bg-cf-panel/90 text-cf-muted border-cf-border hover:text-cf-text hover:bg-cf-raised"
                }`}
              >
                {status.gpu_accelerated ? (
                  <>
                    <Zap className="w-3 h-3 text-cf-accent" />
                    <span>GPU {status.hw_encoder?.replace("h264_", "").toUpperCase()}</span>
                  </>
                ) : (
                  <>
                    <Cpu className="w-3 h-3 text-cf-dim" />
                    <span>CPU · {status.cpu_thread_budget || 4}T Cap</span>
                  </>
                )}
              </button>
            )}

            <button
              type="button"
              onClick={() => setShowPalette(true)}
              aria-label="Quick search commands"
              title="Quick Jump & Commands (Ctrl+K)"
              className="hidden sm:inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-full border border-cf-border/90 bg-cf-panel/90 hover:bg-cf-raised hover:border-cf-accent/40 text-cf-muted hover:text-cf-text text-[11px] transition-all cursor-pointer"
            >
              <Search className="w-3.5 h-3.5" />
              <span className="font-mono text-[10px]">Ctrl+K</span>
            </button>

            <button
              type="button"
              onClick={() => setShowShortcuts(true)}
              aria-label="Keyboard shortcuts"
              title="Keyboard Shortcuts & Touch Gestures (?)"
              className="hidden sm:inline-flex items-center justify-center p-2 rounded-full border border-cf-border/90 bg-cf-panel/90 hover:bg-cf-raised hover:border-cf-accent/40 text-cf-muted hover:text-cf-text transition-all cursor-pointer"
            >
              <Keyboard className="w-3.5 h-3.5" />
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle theme"
              className="p-2 rounded-full border border-cf-border/90 bg-cf-panel/90 hover:bg-cf-raised hover:border-cf-accent/40 text-cf-muted hover:text-cf-text transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/40"
              title={theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode"}
            >
              {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </button>

            <Link
              href="/projects/new"
              className="inline-flex items-center gap-1.5 px-2.5 sm:px-4 py-2 rounded-full bg-cf-accent hover:bg-cf-accent/90 active:scale-[0.98] text-cf-accent-ink text-xs sm:text-[13px] font-semibold shadow-[0_1px_0_0_rgba(255,255,255,0.28)_inset,0_6px_18px_-6px_rgb(var(--cf-accent)/0.55)] transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55"
              aria-label="Import Video"
            >
              <Plus className="w-4 h-4" />
              <span className="hidden sm:inline">Import Video</span>
            </Link>
          </div>
        </div>
      </header>

      {/* Mobile Bottom Navigation Bar (Android / Motorola Edge 40 Neo thumb zone; hidden on md+ PC) */}
      <nav
        aria-label="Mobile Navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-40 border-t border-cf-border/80 bg-cf-panel/95 backdrop-blur-2xl px-1.5 pt-1 pb-[max(0.4rem,env(safe-area-inset-bottom))] shadow-[0_-10px_30px_-18px_rgba(0,0,0,0.85)]"
      >
        <div className="grid grid-cols-6 gap-0.5 max-w-lg mx-auto">
          {mobileTabLink("/", "Studio 1", Video)}
          {mobileTabLink("/studio-2", "Studio 2", Mic)}
          {mobileTabLink("/studio-3", "Studio 3", BookOpen)}
          {mobileTabLink("/face-trainer", "Trainer", ScanFace)}
          {mobileTabLink("/presets", "Presets", Palette)}
          {mobileTabLink("/analytics", "Stats", BarChart3)}
        </div>
      </nav>

      {/* Live Tunnel Status & PC -> Phone Config Sync Banner */}
      <div className="max-w-[1440px] w-full mx-auto px-3 sm:px-6 lg:px-8 pt-2 empty:hidden">
        <TunnelHealthBanner onOpenDiagnostics={openDiagnostics} />
      </div>

      {showDiag && (
        <div
          className="fixed inset-0 z-[100] bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setShowDiag(false)}
          role="dialog"
          aria-modal="true"
          aria-label="Offline Hardware and Engine Diagnostics"
        >
          <div
            className="cf-animate-enter bg-cf-panel border border-cf-border rounded-2xl max-w-lg w-full max-h-[85vh] flex flex-col overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4 border-b border-cf-border bg-cf-deep/85 flex items-center justify-between shrink-0">
              <div className="flex items-center gap-2.5">
                <span className="p-2 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent">
                  <ShieldCheck className="w-4 h-4" />
                </span>
                <div>
                  <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                    Hardware &amp; AI Engine Diagnostics
                  </h3>
                  <p className="text-[11px] text-cf-dim">
                    Live GPU encode, CPU anti-freeze caps &amp; AI provider health
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setShowDiag(false)}
                className="p-1.5 rounded-full text-cf-muted hover:text-cf-text hover:bg-cf-raised transition-colors cursor-pointer"
                aria-label="Close diagnostics"
                title="Close (Esc)"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-4 text-xs overflow-y-auto">
              <div className="p-3.5 rounded-xl bg-cf-deep border border-cf-border space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Cloud className="w-4 h-4 text-cf-accent shrink-0" />
                    <div>
                      <div className="font-semibold text-cf-text">
                        Google Colab T4 Remote Accelerator
                      </div>
                      <div className="text-[11px] text-cf-dim">
                        Offload Whisper, YuNet, RapidOCR &amp; NVENC rendering to free Colab T4 GPU
                      </div>
                    </div>
                  </div>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-mono uppercase border shrink-0 ${
                      remoteConfig
                        ? "bg-cf-moss border-cf-accent/50 text-cf-accent"
                        : "bg-cf-panel border-cf-border text-cf-muted"
                    }`}
                  >
                    {remoteConfig ? "Remote Active" : "Local PC"}
                  </span>
                </div>

                {/* One-Paste Smart Connect */}
                <label className="block space-y-1">
                  <span className="text-[10px] font-mono uppercase text-cf-accent inline-flex items-center gap-1">
                    <ClipboardPaste className="w-3 h-3" /> One-Paste Smart Connect (Optional)
                  </span>
                  <textarea
                    rows={2}
                    value={smartPasteText}
                    onChange={(e) => handleSmartPasteApply(e.target.value)}
                    placeholder="Paste full Colab/Kaggle output containing Tunnel URL & Access Token..."
                    className="w-full px-3 py-1.5 rounded-lg bg-cf-panel border border-dashed border-cf-accent/40 text-cf-text font-mono text-[10px] focus:outline-none focus:border-cf-accent resize-none"
                  />
                </label>

                <div className="grid grid-cols-1 gap-2">
                  <label className="space-y-1">
                    <span className="text-[10px] font-mono uppercase text-cf-muted">
                      Colab Tunnel URL (from ClipCat_Colab_T4.ipynb)
                    </span>
                    <input
                      type="url"
                      value={colabUrl}
                      onChange={(e) => setColabUrl(e.target.value)}
                      placeholder="https://xxxx-xxxx.trycloudflare.com"
                      className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[10px] font-mono uppercase text-cf-muted inline-flex items-center gap-1">
                      <KeyRound className="w-3 h-3" /> Access Token
                    </span>
                    <input
                      type="password"
                      value={colabToken}
                      onChange={(e) => setColabToken(e.target.value)}
                      placeholder="Paste session token printed in Colab"
                      className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                    />
                  </label>
                </div>

                {colabMessage && (
                  <div
                    className={`px-3 py-2 rounded-lg font-mono text-[11px] border ${
                      colabMessage.kind === "ok"
                        ? "bg-cf-moss/60 border-cf-accent/40 text-cf-accent"
                        : "bg-cf-warn/10 border-cf-warn/40 text-cf-warn"
                    }`}
                  >
                    {colabMessage.text}
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={colabBusy || !colabUrl.trim() || !colabToken.trim()}
                    onClick={handleTestColab}
                    className="px-3 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised disabled:opacity-50 text-cf-text border border-cf-border font-medium cursor-pointer"
                  >
                    {colabBusy ? "Checking..." : "Test Connection"}
                  </button>
                  <button
                    type="button"
                    disabled={colabBusy || !colabUrl.trim() || !colabToken.trim()}
                    onClick={handleConnectColab}
                    className="px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 disabled:opacity-50 text-cf-accent-ink font-semibold cursor-pointer"
                  >
                    Connect Colab T4
                  </button>
                  {remoteConfig && (
                    <button
                      type="button"
                      disabled={colabBusy}
                      onClick={handleDisconnectColab}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised text-cf-muted hover:text-cf-text border border-cf-border font-medium cursor-pointer ml-auto"
                    >
                      <RotateCcw className="w-3 h-3" /> Use 100% Local
                    </button>
                  )}
                </div>

                {/* Encrypted Auto Cloud Sync (PC <-> Vercel <-> Phone) */}
                <div className="pt-3 mt-1 border-t border-cf-border/75 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-[11px] font-semibold text-cf-text flex items-center gap-1.5">
                        <Cloud className="w-3.5 h-3.5 text-cf-accent" />
                        Auto Sync: PC → Vercel → Phone
                      </div>
                      <div className="text-[10px] text-cf-dim">
                        Encrypts &amp; auto-syncs: Tunnel URL/Token · Colab &amp; Kaggle Links · YouTube Client ID &amp; History · Brand Kit · Glossaries · Display Prefs
                      </div>
                    </div>
                    {syncProbe && (
                      <span
                        className={`px-2 py-0.5 rounded-full text-[9px] font-mono border ${
                          syncProbe.configured
                            ? "bg-cf-moss/50 border-cf-accent/35 text-cf-accent"
                            : "bg-cf-warn/10 border-cf-warn/35 text-cf-warn"
                        }`}
                      >
                        {syncProbe.configured
                          ? syncSavedSecret
                            ? "Sync Ready"
                            : "Set Passcode"
                          : !syncProbe.blobConfigured
                          ? "Needs Blob Store"
                          : "Needs Secret"}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-col sm:flex-row gap-2">
                    <input
                      type="password"
                      value={syncSecretInput}
                      onChange={(e) => setSyncSecretInput(e.target.value)}
                      placeholder="Sync passcode (same as SEND_TO_PHONE_SECRET)"
                      className="flex-1 px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                    />
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        disabled={syncBusy}
                        onClick={handleSaveAndSyncNow}
                        className="px-2.5 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 disabled:opacity-50 text-cf-accent-ink font-semibold text-[11px] cursor-pointer"
                      >
                        {syncBusy ? "Syncing..." : "Save & Sync"}
                      </button>
                      {syncSavedSecret && (
                        <button
                          type="button"
                          disabled={syncBusy}
                          onClick={handlePullCloudNow}
                          className="px-2.5 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised disabled:opacity-50 text-cf-text border border-cf-border font-medium text-[11px] cursor-pointer"
                        >
                          Pull Latest
                        </button>
                      )}
                    </div>
                  </div>

                  {syncMeta && (
                    <div className="text-[10px] font-mono text-cf-dim">
                      Last {syncMeta.lastDirection} ({syncMeta.updatedBy || "web"}):{" "}
                      {new Date(syncMeta.lastSyncedAt).toLocaleString()}
                    </div>
                  )}

                  {syncStatusMsg && (
                    <div
                      className={`px-2.5 py-1.5 rounded-lg font-mono text-[10px] border ${
                        syncStatusMsg.kind === "ok"
                          ? "bg-cf-moss/50 border-cf-accent/35 text-cf-accent"
                          : "bg-cf-warn/10 border-cf-warn/40 text-cf-warn"
                      }`}
                    >
                      {syncStatusMsg.text}
                    </div>
                  )}
                </div>

                {/* Persistent Quick-Launch Links for Google Colab & Kaggle Notebooks */}
                <div className="pt-3 mt-1 border-t border-cf-border/75 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-[11px] font-semibold text-cf-text">
                        Saved Notebook Links (GPU T4 + CPU Backups)
                      </div>
                      <div className="text-[10px] text-cf-dim">
                        Persists across restarts so you can open notebooks &amp; start the backend in one click
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={handleSaveNotebooks}
                        disabled={!editingNotebooks}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-accent hover:bg-cf-accent/90 disabled:opacity-40 text-cf-accent-ink font-semibold text-[11px] cursor-pointer disabled:cursor-not-allowed"
                      >
                        <Save className="w-3 h-3" /> Save
                      </button>
                      <button
                        type="button"
                        onClick={handleEditNotebooks}
                        disabled={editingNotebooks}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel hover:bg-cf-raised disabled:opacity-40 text-cf-text border border-cf-border font-medium text-[11px] cursor-pointer disabled:cursor-not-allowed"
                      >
                        <Pencil className="w-3 h-3" /> Edit
                      </button>
                    </div>
                  </div>

                  {editingNotebooks ? (
                    <div className="grid grid-cols-1 gap-2">
                      <label className="space-y-1">
                        <span className="text-[10px] font-mono uppercase text-cf-muted">
                          Google Colab Notebook Link
                        </span>
                        <input
                          type="url"
                          value={colabNotebookInput}
                          onChange={(e) => {
                            setColabNotebookInput(e.target.value);
                            setNotebookFeedback(null);
                          }}
                          placeholder="https://colab.research.google.com/drive/..."
                          className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-[10px] font-mono uppercase text-cf-muted">
                          Kaggle T4 Notebook Link
                        </span>
                        <input
                          type="url"
                          value={kaggleNotebookInput}
                          onChange={(e) => {
                            setKaggleNotebookInput(e.target.value);
                            setNotebookFeedback(null);
                          }}
                          placeholder="https://www.kaggle.com/code/..."
                          className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-[10px] font-mono uppercase text-cf-muted">
                          CPU Colab Notebook Link (When T4 Busy)
                        </span>
                        <input
                          type="url"
                          value={colabCpuNotebookInput}
                          onChange={(e) => {
                            setColabCpuNotebookInput(e.target.value);
                            setNotebookFeedback(null);
                          }}
                          placeholder="https://colab.research.google.com/drive/..."
                          className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-[10px] font-mono uppercase text-cf-muted">
                          CPU Kaggle Notebook Link (When T4 Busy)
                        </span>
                        <input
                          type="url"
                          value={kaggleCpuNotebookInput}
                          onChange={(e) => {
                            setKaggleCpuNotebookInput(e.target.value);
                            setNotebookFeedback(null);
                          }}
                          placeholder="https://www.kaggle.com/code/..."
                          className="w-full px-3 py-2 rounded-lg bg-cf-panel border border-cf-border text-cf-text font-mono text-[11px] focus:outline-none focus:border-cf-accent"
                        />
                      </label>
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-2">
                      {savedNotebooks.colab ? (
                        <a
                          href={savedNotebooks.colab}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel border border-cf-border hover:border-cf-accent/60 hover:bg-cf-moss/35 transition-colors group"
                        >
                          <div className="min-w-0">
                            <div className="text-[10px] font-mono uppercase text-cf-muted">
                              Google Colab Notebook
                            </div>
                            <div className="text-[11px] font-mono text-cf-accent truncate group-hover:underline">
                              {savedNotebooks.colab}
                            </div>
                          </div>
                          <ExternalLink className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                        </a>
                      ) : (
                        <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel/60 border border-dashed border-cf-border text-[11px] text-cf-dim">
                          <span>No Google Colab notebook link saved yet.</span>
                          <button
                            type="button"
                            onClick={handleEditNotebooks}
                            className="text-cf-accent hover:underline cursor-pointer shrink-0"
                          >
                            Add link
                          </button>
                        </div>
                      )}

                      {savedNotebooks.kaggle ? (
                        <a
                          href={savedNotebooks.kaggle}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel border border-cf-border hover:border-cf-accent/60 hover:bg-cf-moss/35 transition-colors group"
                        >
                          <div className="min-w-0">
                            <div className="text-[10px] font-mono uppercase text-cf-muted">
                              Kaggle Notebook
                            </div>
                            <div className="text-[11px] font-mono text-cf-accent truncate group-hover:underline">
                              {savedNotebooks.kaggle}
                            </div>
                          </div>
                          <ExternalLink className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                        </a>
                      ) : (
                        <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel/60 border border-dashed border-cf-border text-[11px] text-cf-dim">
                          <span>No Kaggle T4 notebook link saved yet.</span>
                          <button
                            type="button"
                            onClick={handleEditNotebooks}
                            className="text-cf-accent hover:underline cursor-pointer shrink-0"
                          >
                            Add link
                          </button>
                        </div>
                      )}

                      {savedNotebooks.colabCpu ? (
                        <a
                          href={savedNotebooks.colabCpu}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel border border-cf-border hover:border-cf-accent/60 hover:bg-cf-moss/35 transition-colors group"
                        >
                          <div className="min-w-0">
                            <div className="text-[10px] font-mono uppercase text-cf-muted">
                              CPU Colab Notebook
                            </div>
                            <div className="text-[11px] font-mono text-cf-accent truncate group-hover:underline">
                              {savedNotebooks.colabCpu}
                            </div>
                          </div>
                          <ExternalLink className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                        </a>
                      ) : (
                        <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel/60 border border-dashed border-cf-border text-[11px] text-cf-dim">
                          <span>No CPU Colab notebook link saved yet.</span>
                          <button
                            type="button"
                            onClick={handleEditNotebooks}
                            className="text-cf-accent hover:underline cursor-pointer shrink-0"
                          >
                            Add link
                          </button>
                        </div>
                      )}

                      {savedNotebooks.kaggleCpu ? (
                        <a
                          href={savedNotebooks.kaggleCpu}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel border border-cf-border hover:border-cf-accent/60 hover:bg-cf-moss/35 transition-colors group"
                        >
                          <div className="min-w-0">
                            <div className="text-[10px] font-mono uppercase text-cf-muted">
                              CPU Kaggle Notebook
                            </div>
                            <div className="text-[11px] font-mono text-cf-accent truncate group-hover:underline">
                              {savedNotebooks.kaggleCpu}
                            </div>
                          </div>
                          <ExternalLink className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                        </a>
                      ) : (
                        <div className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-cf-panel/60 border border-dashed border-cf-border text-[11px] text-cf-dim">
                          <span>No CPU Kaggle notebook link saved yet.</span>
                          <button
                            type="button"
                            onClick={handleEditNotebooks}
                            className="text-cf-accent hover:underline cursor-pointer shrink-0"
                          >
                            Add link
                          </button>
                        </div>
                      )}
                    </div>
                  )}

                  {notebookFeedback && (
                    <div
                      className={`px-3 py-1.5 rounded-lg font-mono text-[10px] border ${
                        notebookFeedback.kind === "ok"
                          ? "bg-cf-moss/50 border-cf-accent/35 text-cf-accent"
                          : "bg-cf-warn/10 border-cf-warn/40 text-cf-warn"
                      }`}
                    >
                      {notebookFeedback.text}
                    </div>
                  )}
                </div>

                {/* Cross-Device Sync, Download Folders, Backup & Accessibility */}
                <div className="pt-3 mt-1 border-t border-cf-border/75 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-cf-text">
                      Phone Sync, Clip Folders &amp; Accessibility
                    </span>
                    <button
                      type="button"
                      onClick={() => setShowFolderModal(true)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-border text-[10px] text-cf-accent font-medium cursor-pointer"
                    >
                      <FolderTree className="w-3 h-3" />
                      {folderLabel || "Set Clip Folders (1/2/3)"}
                    </button>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={handleCopyPhoneSyncLink}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-border text-[11px] text-cf-text font-medium cursor-pointer"
                    >
                      <Share2 className="w-3 h-3 text-cf-accent" /> Copy PC → Phone Sync Link
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowSyncQr((v) => !v)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-accent/40 text-[11px] text-cf-accent font-medium cursor-pointer"
                    >
                      {showSyncQr ? "Hide QR" : "Scan QR"}
                    </button>
                    <label className="inline-flex items-center gap-1.5 text-[10px] text-cf-muted cursor-pointer">
                      <input
                        type="checkbox"
                        checked={syncIncludeToken}
                        onChange={(e) => setSyncIncludeToken(e.target.checked)}
                        className="cf-checkbox w-3.5 h-3.5"
                      />
                      Include Tunnel Token
                    </label>
                  </div>

                  {showSyncQr && (
                    <div className="p-3 rounded-xl bg-cf-panel border border-cf-border flex flex-col sm:flex-row items-center gap-3">
                      <QrCodeSvg value={buildSyncShareUrl({ includeToken: syncIncludeToken })} size={136} />
                      <div className="text-[11px] text-cf-muted space-y-1 text-center sm:text-left">
                        <div className="font-semibold text-cf-text">Point your phone camera here</div>
                        <p>
                          Transfers your saved Colab/Kaggle notebook URLs, YouTube Client ID, series
                          character glossaries{syncIncludeToken ? ", and active tunnel token" : ""} in
                          one scan — zero cloud database.
                        </p>
                      </div>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => downloadFullBackup()}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-border text-[10px] text-cf-text cursor-pointer"
                    >
                      <Download className="w-3 h-3 text-cf-accent" /> Export Backup (.json)
                    </button>
                    <button
                      type="button"
                      onClick={() => backupInputRef.current?.click()}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-border text-[10px] text-cf-text cursor-pointer"
                    >
                      <Upload className="w-3 h-3 text-cf-accent" /> Import Backup
                    </button>
                    <input
                      ref={backupInputRef}
                      type="file"
                      accept="application/json,.json"
                      className="hidden"
                      onChange={handleImportBackupFile}
                    />
                    <button
                      type="button"
                      onClick={() => {
                        const next = { highContrast: !highContrast, reduceMotion };
                        setHighContrast(next.highContrast);
                        saveA11yPrefs(next);
                      }}
                      className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border text-[10px] cursor-pointer ${
                        highContrast
                          ? "bg-cf-moss border-cf-accent/50 text-cf-accent"
                          : "bg-cf-panel border-cf-border text-cf-muted"
                      }`}
                    >
                      <Contrast className="w-3 h-3" /> High Contrast
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const next = { highContrast, reduceMotion: !reduceMotion };
                        setReduceMotion(next.reduceMotion);
                        saveA11yPrefs(next);
                      }}
                      className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border text-[10px] cursor-pointer ${
                        reduceMotion
                          ? "bg-cf-moss border-cf-accent/50 text-cf-accent"
                          : "bg-cf-panel border-cf-border text-cf-muted"
                      }`}
                    >
                      Reduce Motion
                    </button>
                  </div>

                  {syncFeedback && (
                    <div className="px-2.5 py-1.5 rounded-lg bg-cf-moss/40 border border-cf-accent/35 text-[10px] font-mono text-cf-accent">
                      {syncFeedback}
                    </div>
                  )}
                </div>

                {/* Channel Brand Preset Kit */}
                <div className="pt-3 mt-1 border-t border-cf-border/75 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold text-cf-text">
                      Channel Brand Preset Kit
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        saveBrandKit(brandKit);
                        setSyncFeedback("Saved Brand Preset Kit!");
                      }}
                      className="px-2.5 py-1 rounded-lg bg-cf-accent text-cf-accent-ink font-semibold text-[10px] cursor-pointer"
                    >
                      Save Kit
                    </button>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                    <input
                      type="text"
                      value={brandKit.channelName}
                      onChange={(e) => setBrandKit({ ...brandKit, channelName: e.target.value })}
                      placeholder="Channel Name"
                      className="px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-[11px] text-cf-text"
                    />
                    <input
                      type="text"
                      value={brandKit.defaultOutroText}
                      onChange={(e) => setBrandKit({ ...brandKit, defaultOutroText: e.target.value })}
                      placeholder="Default Outro (e.g. Follow for Part 2!)"
                      className="px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border text-[11px] text-cf-text"
                    />
                  </div>
                </div>

                {/* Temp Cache Cleanup */}
                {cacheStats && (
                  <div className="pt-2.5 border-t border-cf-border/60 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="text-cf-muted font-mono">
                      Temp: {((cacheStats.temp_bytes + cacheStats.picker_prep_bytes) / (1024 * 1024)).toFixed(1)} MB · Cache: {(cacheStats.cache_bytes / (1024 * 1024)).toFixed(1)} MB
                    </span>
                    <button
                      type="button"
                      disabled={cleaningCache}
                      onClick={async () => {
                        setCleaningCache(true);
                        try {
                          const res = await api.cleanupSystemCache();
                          const cs = await api.getSystemCacheStats().catch(() => null);
                          if (cs) setCacheStats(cs);
                          setSyncFeedback(
                            `Cleaned ${res.removed_files} temp files (${(res.freed_bytes / (1024 * 1024)).toFixed(1)} MB freed).`
                          );
                        } catch (err) {
                          setSyncFeedback(err instanceof Error ? err.message : "Cleanup failed.");
                        } finally {
                          setCleaningCache(false);
                        }
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-cf-panel hover:bg-cf-raised border border-cf-border text-[10px] text-cf-warn font-medium cursor-pointer disabled:opacity-50"
                    >
                      <Trash2 className="w-3 h-3" /> {cleaningCache ? "Cleaning..." : "Clean Temp Cache"}
                    </button>
                  </div>
                )}
              </div>

              {diag ? (
                <>
                  <div className="grid grid-cols-2 gap-2.5 font-mono">
                    <div className="p-3 rounded-xl bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">GPU Encoder</div>
                      <div className="text-cf-text font-semibold mt-0.5">{String(diag.hw_encoder || "libx264")}</div>
                    </div>
                    <div className="p-3 rounded-xl bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">GPU Decoder</div>
                      <div className="text-cf-text font-semibold mt-0.5">{String(diag.hw_decoder || "CPU fallback")}</div>
                    </div>
                    <div className="p-3 rounded-xl bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">Whisper ASR</div>
                      <div className="text-cf-text font-semibold mt-0.5">{status?.whisper_model || "small"} (offline)</div>
                    </div>
                    <div className="p-3 rounded-xl bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">CPU Safety Cap</div>
                      <div className="text-cf-text font-semibold mt-0.5">
                        {String(diag.cpu_thread_budget || 4)} threads · Below-Normal
                      </div>
                    </div>
                  </div>
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-mono uppercase text-cf-muted">Toolchain</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                      {Array.isArray(diag.tools) &&
                        (diag.tools as { name: string; present: boolean; version?: string }[]).map((t) => (
                          <div
                            key={t.name}
                            className="flex items-center justify-between px-3 py-2 rounded-xl bg-cf-deep border border-cf-border font-mono"
                          >
                            <span className="text-cf-text">{t.name}</span>
                            {t.present ? (
                              <span className="inline-flex items-center gap-1 text-cf-accent">
                                <CheckCircle2 className="w-3.5 h-3.5" /> Ready
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1 text-cf-warn">
                                <AlertCircle className="w-3.5 h-3.5" /> Optional
                              </span>
                            )}
                          </div>
                        ))}
                    </div>
                  </div>
                  {status?.providers && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-mono uppercase text-cf-muted">
                        AI &amp; TTS Providers ({status.local_only ? "Local-Only Lock ON" : "Cloud Permitted"})
                      </div>
                      {Object.values(status.providers).map((p) => (
                        <div
                          key={p.provider_id}
                          className="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-cf-deep border border-cf-border font-mono text-[11px]"
                        >
                          <div className="min-w-0">
                            <div className="text-cf-text truncate">{p.display_name}</div>
                            <div className="text-[10px] text-cf-dim truncate">
                              {p.model_id} · {p.reason}
                            </div>
                          </div>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] uppercase shrink-0 border ${
                              p.state === "available"
                                ? "text-cf-accent border-cf-accent/40 bg-cf-moss/50"
                                : p.state === "configured" || p.state === "not checked"
                                ? "text-cf-text border-cf-border bg-cf-panel"
                                : p.state === "rate-limited" || p.state === "error"
                                ? "text-cf-warn border-cf-warn/40 bg-cf-warn/10"
                                : "text-cf-dim border-cf-border bg-cf-panel"
                            }`}
                          >
                            {p.state}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                  {transCap && (
                    <div className="p-3 rounded-xl bg-cf-deep border border-cf-border font-mono text-[11px] text-cf-muted">
                      Translation: Argos{" "}
                      {transCap.argos_installed
                        ? `installed (${transCap.installed_pairs.length} pairs)`
                        : "not installed"}{" "}
                      · Offline Mode: {diag.local_only ? "ON" : "OFF"}
                    </div>
                  )}
                </>
              ) : diagError ? (
                <div className="py-5 px-4 rounded-xl bg-cf-deep border border-cf-warn/40 text-cf-warn font-mono text-[11px]">
                  Backend unreachable ({diagError}). Start your local backend or connect a Colab T4
                  tunnel above.
                </div>
              ) : (
                <div className="py-8 text-center text-cf-muted font-mono">Loading diagnostics...</div>
              )}
            </div>
            <div className="px-5 py-3.5 border-t border-cf-border bg-cf-deep/65 flex justify-end shrink-0">
              <button
                type="button"
                onClick={() => setShowDiag(false)}
                className="px-4 py-1.5 rounded-full bg-cf-raised hover:bg-cf-border text-cf-text text-xs font-medium border border-cf-border transition-colors cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
      <CommandPalette
        open={showPalette}
        onClose={() => setShowPalette(false)}
        onOpenDiagnostics={openDiagnostics}
        onOpenFolderSetup={() => setShowFolderModal(true)}
      />

      <ShortcutCheatSheetModal
        open={showShortcuts}
        onClose={() => setShowShortcuts(false)}
      />

      <DownloadFolderModal
        open={showFolderModal}
        onClose={() => setShowFolderModal(false)}
        onReady={(prefs) => {
          setFolderLabel(`${prefs.rootFolderName} (Studio 1/2/3)`);
          setShowFolderModal(false);
          setSyncFeedback(`Saved folder layout: ${prefs.rootFolderName}/Studio 1, 2, 3`);
        }}
      />
    </>
  );
};
