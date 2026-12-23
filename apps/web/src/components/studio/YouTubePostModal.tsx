"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  ExternalLink,
  Image as ImageIcon,
  KeyRound,
  Loader2,
  Share2,
  ShieldCheck,
  UploadCloud,
  X,
  Youtube,
} from "lucide-react";
import { api } from "@/lib/api";
import { fetchTunnelBlob } from "@/lib/tunnelMedia";
import {
  checkYouTubeMetadataWarnings,
  generateShortsHookIdeas,
  getNextStaggeredScheduleLocal,
  getSavedYouTubeClientId,
  getYouTubeQuotaStatus,
  recordYouTubeQuotaUnits,
  recordYouTubeUploadHistory,
  requestYouTubeAccessToken,
  saveYouTubeClientId,
  shareVideoNative,
  uploadVideoToYouTubeResumable,
  uploadYouTubeThumbnail,
  YOUTUBE_CATEGORIES,
  YouTubePrivacyStatus,
  YouTubeUploadResult,
} from "@/lib/youtubeUpload";
import { translateError } from "@/lib/errorTranslator";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";

export interface YouTubePostTarget {
  jobId: string;
  clipIndex: number;
  title: string;
  defaultCaption?: string;
  videoUrlOverride?: string;
  coverUrlOverride?: string | null;
  postPackText?: string;
  sourceStudio?: string;
}

function formatMb(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 MB";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  if (mb >= 10) return `${mb.toFixed(1)} MB`;
  return `${mb.toFixed(2)} MB`;
}

function extractHashtags(text: string): string[] {
  const matches = text.match(/#[a-zA-Z0-9_]+/g) || [];
  return Array.from(new Set(matches.map((m) => m.slice(1)))).slice(0, 15);
}

function ensureShortsTag(title: string, enabled: boolean): string {
  const clean = title.trim();
  const hasShorts = /#shorts\b/i.test(clean);
  if (enabled && !hasShorts) {
    return `${clean.slice(0, 91).trim()} #Shorts`.trim();
  }
  if (!enabled && hasShorts) {
    return clean.replace(/\s*#shorts\b/gi, "").trim();
  }
  return clean.slice(0, 100);
}

export const YouTubePostModal: React.FC<{
  target: YouTubePostTarget;
  onClose: () => void;
}> = ({ target, onClose }) => {
  const { toast } = useStudio();

  const initialDesc = useMemo(
    () => (target.defaultCaption || target.postPackText || "").trim(),
    [target.defaultCaption, target.postPackText]
  );
  const initialTags = useMemo(() => {
    const found = extractHashtags(`${target.title} ${initialDesc}`);
    if (!found.some((t) => t.toLowerCase() === "shorts")) {
      found.unshift("Shorts");
    }
    return found.slice(0, 15).join(", ");
  }, [target.title, initialDesc]);

  const [includeShortsTag, setIncludeShortsTag] = useState(true);
  const [title, setTitle] = useState(() => ensureShortsTag(target.title || "ClipCat Short", true));
  const [description, setDescription] = useState(initialDesc);
  const [tagsInput, setTagsInput] = useState(initialTags);
  const [privacyStatus, setPrivacyStatus] = useState<YouTubePrivacyStatus>("private");
  const [categoryId, setCategoryId] = useState("24");
  const [madeForKids, setMadeForKids] = useState(false);
  const [scheduleLocal, setScheduleLocal] = useState("");

  const [clientId, setClientId] = useState("");
  const [showSetupGuide, setShowSetupGuide] = useState(false);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [tokenExpiresAt, setTokenExpiresAt] = useState(0);
  const [authBusy, setAuthBusy] = useState(false);

  const [loadingClip, setLoadingClip] = useState(true);
  const [videoBlob, setVideoBlob] = useState<Blob | null>(null);
  const [clipError, setClipError] = useState<string | null>(null);

  const [uploading, setUploading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const [uploadStage, setUploadStage] = useState("");
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [result, setResult] = useState<YouTubeUploadResult | null>(null);

  const [sharingNative, setSharingNative] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [quota, setQuota] = useState(() => getYouTubeQuotaStatus());
  const [thumbFile, setThumbFile] = useState<Blob | null>(null);
  const [thumbLabel, setThumbLabel] = useState<string>("");
  const [useCoverAsThumb, setUseCoverAsThumb] = useState(Boolean(target.coverUrlOverride));

  const metadataWarnings = useMemo(
    () => checkYouTubeMetadataWarnings({ title, description }),
    [title, description]
  );
  const hookIdeas = useMemo(
    () => generateShortsHookIdeas({ title, description }),
    [title, description]
  );
  const [showHookIdeas, setShowHookIdeas] = useState(false);

  const currentOrigin =
    typeof window !== "undefined" ? window.location.origin : "https://your-app.vercel.app";

  useEffect(() => {
    const saved = getSavedYouTubeClientId();
    setClientId(saved);
    if (!saved) setShowSetupGuide(true);
    const onYtChanged = () => {
      const next = getSavedYouTubeClientId();
      setClientId(next);
      if (next) setShowSetupGuide(false);
    };
    window.addEventListener("clipcat:youtube-client-id-changed", onYtChanged);
    return () => window.removeEventListener("clipcat:youtube-client-id-changed", onYtChanged);
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !uploading) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, uploading]);

  useEffect(() => {
    let cancelled = false;
    const loadBlob = async () => {
      setLoadingClip(true);
      setClipError(null);
      try {
        const srcUrl =
          target.videoUrlOverride || api.getDownloadUrl(target.jobId, target.clipIndex);
        const blob = await fetchTunnelBlob(srcUrl, {
          cache: "no-store",
          expectPrefix: "video/",
        });
        if (!cancelled) setVideoBlob(blob);
      } catch (err) {
        if (!cancelled) {
          setClipError(err instanceof Error ? err.message : "Failed to load rendered MP4.");
        }
      } finally {
        if (!cancelled) setLoadingClip(false);
      }
    };
    loadBlob();
    return () => {
      cancelled = true;
    };
  }, [target.jobId, target.clipIndex, target.videoUrlOverride]);

  const tokenValid = Boolean(accessToken && Date.now() < tokenExpiresAt);

  const handleToggleShortsTag = (checked: boolean) => {
    setIncludeShortsTag(checked);
    setTitle((prev) => ensureShortsTag(prev, checked));
  };

  const handleSaveClientId = (val: string) => {
    setClientId(val);
    saveYouTubeClientId(val);
    if (accessToken) {
      setAccessToken(null);
      setTokenExpiresAt(0);
    }
  };

  const handleConnectGoogle = async () => {
    setAuthBusy(true);
    setUploadError(null);
    try {
      saveYouTubeClientId(clientId);
      const tok = await requestYouTubeAccessToken(clientId);
      setAccessToken(tok.accessToken);
      setTokenExpiresAt(tok.expiresAt);
      toast.success("Google account connected for YouTube upload.");
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Google sign-in failed.");
    } finally {
      setAuthBusy(false);
    }
  };

  const handleUpload = async () => {
    if (!videoBlob) return;
    setUploading(true);
    setUploadError(null);
    setUploadPct(2);
    setUploadStage("Authorizing YouTube upload session...");

    try {
      let token = tokenValid ? accessToken : null;
      if (!token) {
        saveYouTubeClientId(clientId);
        const fresh = await requestYouTubeAccessToken(clientId);
        token = fresh.accessToken;
        setAccessToken(fresh.accessToken);
        setTokenExpiresAt(fresh.expiresAt);
      }

      let publishAtIso: string | null = null;
      if (privacyStatus === "private" && scheduleLocal) {
        const dt = new Date(scheduleLocal);
        if (!Number.isNaN(dt.getTime())) {
          publishAtIso = dt.toISOString();
        }
      }

      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      setUploadStage("Uploading byte-identical MP4 straight to YouTube...");
      const res = await uploadVideoToYouTubeResumable({
        accessToken: token,
        blob: videoBlob,
        title: title.trim(),
        description,
        tags,
        privacyStatus,
        categoryId,
        madeForKids,
        publishAt: publishAtIso,
        onProgress: (pct, loaded, total) => {
          setUploadPct(pct);
          setUploadStage(`Uploading ${formatMb(loaded)} / ${formatMb(total)} (${pct}%)`);
        },
      });

      recordYouTubeQuotaUnits(1600);
      recordYouTubeUploadHistory({
        id: res.id,
        title: title.trim(),
        url: res.url,
        uploadedAt: new Date().toISOString(),
        publishAt: publishAtIso,
      });
      setQuota(getYouTubeQuotaStatus());

      // Optional custom thumbnail upload (default cover OR picked local image)
      try {
        let thumbBlob: Blob | null = thumbFile;
        if (!thumbBlob && useCoverAsThumb && target.coverUrlOverride) {
          thumbBlob = await fetchTunnelBlob(target.coverUrlOverride, {
            cache: "no-store",
            expectPrefix: "image/",
          });
        }
        if (thumbBlob) {
          setUploadStage("Applying custom YouTube thumbnail...");
          await uploadYouTubeThumbnail({
            accessToken: token,
            videoId: res.id,
            imageBlob: thumbBlob,
          });
          setQuota(getYouTubeQuotaStatus());
        }
      } catch (thumbErr) {
        toast.info(
          `Video uploaded, but custom thumbnail failed: ${
            thumbErr instanceof Error ? thumbErr.message : "unknown error"
          }`
        );
      }

      setUploadPct(100);
      setUploadStage("Published to YouTube!");
      setResult(res);
      toast.success("Video uploaded directly to YouTube.");
    } catch (err) {
      const friendly = translateError(err);
      setUploadError(`${friendly.title}: ${friendly.explanation}`);
      setUploadStage("");
    } finally {
      setUploading(false);
    }
  };

  const handleNativeShare = async () => {
    if (!videoBlob) return;
    setSharingNative(true);
    setUploadError(null);
    try {
      // Copy caption ahead of time so user can paste immediately in the YouTube app
      const packText = `${title.trim()}\n\n${description.trim()}`.trim();
      if (packText && navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(packText).catch(() => {});
      }
      const outcome = await shareVideoNative({
        blob: videoBlob,
        fileName: `${target.title.replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 48) || "clipcat"}.mp4`,
        title: title.trim(),
        text: description.trim(),
      });
      if (outcome === "unsupported") {
        toast.info(
          "Native file share isn't supported in this browser. Use Direct Upload above or Download MP4 on Android Chrome."
        );
      } else if (outcome === "shared") {
        toast.success("Handed off to Share Sheet! Title & description copied to clipboard.");
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Native share failed.");
    } finally {
      setSharingNative(false);
    }
  };

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      toast.success("Copied to clipboard");
      window.setTimeout(() => setCopiedKey(null), 1600);
    } catch {
      toast.error("Could not copy to clipboard");
    }
  };

  return (
    <div
      className="fixed inset-0 z-[105] bg-black/75 backdrop-blur-md flex items-end sm:items-center justify-center p-0 sm:p-4"
      onClick={() => {
        if (!uploading) onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-label="Publish to YouTube"
    >
      <div
        className="cf-animate-enter bg-cf-panel border border-cf-border rounded-t-2xl sm:rounded-2xl max-w-xl w-full max-h-[92dvh] flex flex-col overflow-hidden shadow-2xl pb-[env(safe-area-inset-bottom)] sm:pb-0"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-4 sm:px-5 py-3.5 sm:py-4 border-b border-cf-border bg-cf-deep/90 flex items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="p-2 rounded-xl bg-red-500/15 border border-red-500/35 text-red-400 shrink-0">
              <Youtube className="w-4 h-4" />
            </span>
            <div className="min-w-0">
              <h3 className="text-sm font-bold text-cf-text truncate">
                Publish to YouTube
              </h3>
              <p className="text-[11px] text-cf-dim truncate">
                Official YouTube Data API v3 · Direct browser upload · Zero server cost
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={uploading}
            onClick={onClose}
            className="p-1.5 rounded-full text-cf-muted hover:text-cf-text hover:bg-cf-raised disabled:opacity-40 cursor-pointer shrink-0"
            aria-label="Close YouTube publisher"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-4 sm:p-5 space-y-4 overflow-y-auto text-xs">
          {/* Clip status + Daily Free API Quota pill */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5 rounded-xl bg-cf-deep border border-cf-border">
            <div className="flex items-center gap-2 min-w-0">
              {loadingClip ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent shrink-0" />
              ) : clipError ? (
                <AlertTriangle className="w-3.5 h-3.5 text-cf-warn shrink-0" />
              ) : (
                <ShieldCheck className="w-3.5 h-3.5 text-cf-accent shrink-0" />
              )}
              <span className="text-cf-text font-medium truncate">
                {loadingClip
                  ? "Reading rendered MP4..."
                  : clipError
                  ? clipError
                  : `MP4 ready · ${formatMb(videoBlob?.size || 0)}`}
              </span>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <span
                className={`px-2 py-0.5 rounded-full border text-[10px] font-mono ${
                  quota.uploadsRemaining <= 1
                    ? "bg-cf-warn/15 border-cf-warn/40 text-cf-warn"
                    : "bg-cf-moss/50 border-cf-accent/35 text-cf-accent"
                }`}
                title={`Estimated free daily YouTube Data API quota left today (${quota.remainingUnits}/${quota.limit} units)`}
              >
                {quota.uploadsRemaining}/6 API uploads left
              </span>
              {target.sourceStudio && (
                <span className="px-2 py-0.5 rounded-full bg-cf-panel border border-cf-border text-[10px] font-mono text-cf-muted shrink-0">
                  {target.sourceStudio}
                </span>
              )}
            </div>
          </div>

          {!result && metadataWarnings.length > 0 && (
            <div className="px-3 py-2 rounded-xl bg-amber-500/10 border border-amber-500/35 text-amber-200 text-[11px] space-y-0.5">
              {metadataWarnings.map((w) => (
                <div key={w} className="flex items-center gap-1.5">
                  <AlertTriangle className="w-3 h-3 shrink-0" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {result ? (
            <div className="p-4 rounded-2xl bg-cf-moss/40 border border-cf-accent/45 space-y-3">
              <div className="flex items-center gap-2 text-cf-accent font-bold text-sm">
                <CheckCircle2 className="w-5 h-5 shrink-0" />
                Uploaded Directly to YouTube!
              </div>
              <p className="text-xs text-cf-muted">
                Privacy: <strong className="text-cf-text capitalize">{result.privacyStatus}</strong>.
                YouTube may take 1–2 minutes to finish HD/Shorts processing.
              </p>
              <div className="flex items-center gap-2 p-2.5 rounded-xl bg-cf-deep border border-cf-border">
                <span className="font-mono text-[11px] text-cf-accent truncate flex-1">
                  {result.url}
                </span>
                <button
                  type="button"
                  onClick={() => copyText("url", result.url)}
                  className="p-1.5 rounded-lg bg-cf-panel border border-cf-border text-cf-muted hover:text-cf-text cursor-pointer shrink-0"
                  title="Copy Shorts URL"
                >
                  {copiedKey === "url" ? <Check className="w-3.5 h-3.5 text-cf-accent" /> : <Copy className="w-3.5 h-3.5" />}
                </button>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <a
                  href={result.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center justify-center gap-1.5 py-2.5 px-4 rounded-xl bg-red-500 hover:bg-red-500/90 text-white font-semibold text-xs transition"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> Open on YouTube
                </a>
                <a
                  href={`https://studio.youtube.com/video/${result.id}/edit`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center justify-center gap-1.5 py-2.5 px-4 rounded-xl bg-cf-deep border border-cf-border hover:border-cf-accent/50 text-cf-text font-semibold text-xs transition"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> Edit in YouTube Studio
                </a>
              </div>
            </div>
          ) : (
            <>
              {/* Metadata fields */}
              <div className="space-y-3">
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-[11px] font-medium text-cf-muted">
                      Title ({title.length}/100)
                    </label>
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-cf-muted cursor-pointer">
                      <input
                        type="checkbox"
                        checked={includeShortsTag}
                        onChange={(e) => handleToggleShortsTag(e.target.checked)}
                        className="cf-checkbox w-3.5 h-3.5"
                      />
                      Add #Shorts
                    </label>
                  </div>
                  <input
                    type="text"
                    maxLength={100}
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Catchy Shorts title..."
                    className="cf-input py-2 text-xs"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                    <button
                      type="button"
                      onClick={() => setShowHookIdeas((v) => !v)}
                      className="text-[10px] font-medium text-cf-accent hover:underline cursor-pointer"
                    >
                      {showHookIdeas ? "Hide Viral Title & Pinned Comment Ideas" : "Generate 3 Viral Titles + Pinned Comment"}
                    </button>
                    <button
                      type="button"
                      onClick={() => copyText("comment", hookIdeas.pinnedComment)}
                      className="text-[10px] text-cf-muted hover:text-cf-accent cursor-pointer inline-flex items-center gap-1"
                    >
                      {copiedKey === "comment" ? <Check className="w-3 h-3 text-cf-accent" /> : <Copy className="w-3 h-3" />}
                      Copy Pinned Comment
                    </button>
                  </div>
                  {showHookIdeas && (
                    <div className="p-2.5 rounded-xl bg-cf-deep border border-cf-border space-y-1.5 text-[11px]">
                      <div className="text-[10px] font-mono uppercase text-cf-dim">Tap to apply title</div>
                      {hookIdeas.titles.map((idea) => (
                        <button
                          key={idea}
                          type="button"
                          onClick={() => {
                            setTitle(idea.slice(0, 100));
                            setShowHookIdeas(false);
                          }}
                          className="w-full text-left px-2.5 py-1.5 rounded-lg bg-cf-panel border border-cf-border hover:border-cf-accent/55 text-cf-text transition cursor-pointer"
                        >
                          {idea}
                        </button>
                      ))}
                      <div className="pt-1 border-t border-cf-border/50 text-[10px] text-cf-muted">
                        Suggested pinned comment: <span className="text-cf-text">{hookIdeas.pinnedComment}</span>
                      </div>
                    </div>
                  )}
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <label className="text-[11px] font-medium text-cf-muted">
                      Description
                    </label>
                    <button
                      type="button"
                      onClick={() => copyText("desc", `${title}\n\n${description}`.trim())}
                      className="inline-flex items-center gap-1 text-[10px] text-cf-accent hover:underline cursor-pointer"
                    >
                      {copiedKey === "desc" ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                      Copy Title + Desc
                    </button>
                  </div>
                  <textarea
                    rows={3}
                    maxLength={5000}
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="Hook, credit, hashtags..."
                    className="cf-input py-2 text-xs resize-y"
                  />
                </div>

                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-cf-muted">
                    Tags (comma separated)
                  </label>
                  <input
                    type="text"
                    value={tagsInput}
                    onChange={(e) => setTagsInput(e.target.value)}
                    placeholder="Shorts, anime, manhwa, viral"
                    className="cf-input py-2 text-xs"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-cf-muted">
                      Privacy
                    </label>
                    <select
                      value={privacyStatus}
                      onChange={(e) => setPrivacyStatus(e.target.value as YouTubePrivacyStatus)}
                      className="cf-select py-2 text-xs"
                    >
                      <option value="private">Private (Safe Default)</option>
                      <option value="unlisted">Unlisted</option>
                      <option value="public">Public</option>
                    </select>
                  </div>
                  <div className="space-y-1">
                    <label className="text-[11px] font-medium text-cf-muted">
                      Category
                    </label>
                    <select
                      value={categoryId}
                      onChange={(e) => setCategoryId(e.target.value)}
                      className="cf-select py-2 text-xs"
                    >
                      {YOUTUBE_CATEGORIES.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pt-0.5">
                  <label className="inline-flex items-center gap-2 text-[11px] text-cf-muted cursor-pointer">
                    <input
                      type="checkbox"
                      checked={madeForKids}
                      onChange={(e) => setMadeForKids(e.target.checked)}
                      className="cf-checkbox w-3.5 h-3.5"
                    />
                    Made for Kids (COPPA)
                  </label>
                  {privacyStatus === "private" && (
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-cf-muted">
                      <Calendar className="w-3.5 h-3.5 text-cf-dim shrink-0" />
                      <input
                        type="datetime-local"
                        value={scheduleLocal}
                        onChange={(e) => setScheduleLocal(e.target.value)}
                        className="px-2 py-1 rounded-lg bg-cf-deep border border-cf-border text-[11px] text-cf-text focus:outline-none focus:border-cf-accent"
                      />
                      {[4, 6, 12, 24].map((hrs) => (
                        <button
                          key={hrs}
                          type="button"
                          onClick={() => setScheduleLocal(getNextStaggeredScheduleLocal(hrs))}
                          title={`Auto-schedule +${hrs}h after your latest queued Short`}
                          className="px-1.5 py-0.5 rounded bg-cf-panel border border-cf-border hover:border-cf-accent/50 text-[10px] font-mono text-cf-accent cursor-pointer"
                        >
                          +{hrs}h
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {/* Optional Custom Thumbnail / Cover Upload */}
                <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-cf-deep border border-cf-border text-[11px]">
                  <div className="flex items-center gap-2 min-w-0">
                    <ImageIcon className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                    <span className="text-cf-muted truncate">
                      {thumbLabel
                        ? `Custom thumb: ${thumbLabel}`
                        : target.coverUrlOverride && useCoverAsThumb
                        ? "Auto-apply generated Cover as thumbnail"
                        : "Optional custom thumbnail (JPG/PNG)"}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {target.coverUrlOverride && !thumbFile && (
                      <label className="inline-flex items-center gap-1 text-[10px] text-cf-muted cursor-pointer">
                        <input
                          type="checkbox"
                          checked={useCoverAsThumb}
                          onChange={(e) => setUseCoverAsThumb(e.target.checked)}
                          className="cf-checkbox w-3 h-3"
                        />
                        Use Cover
                      </label>
                    )}
                    <label className="px-2 py-0.5 rounded-md bg-cf-panel border border-cf-border hover:border-cf-accent/50 text-[10px] text-cf-text cursor-pointer">
                      Pick Image
                      <input
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        className="hidden"
                        onChange={(e) => {
                          const f = e.target.files?.[0];
                          if (!f) return;
                          setThumbFile(f);
                          setThumbLabel(f.name);
                          setUseCoverAsThumb(false);
                        }}
                      />
                    </label>
                  </div>
                </div>
              </div>

              {/* Android Native Zero-Quota Handoff */}
              <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
                <div className="min-w-0">
                  <div className="font-semibold text-cf-text flex items-center gap-1.5">
                    <Share2 className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                    Share to YouTube App (Android / Zero Quota)
                  </div>
                  <p className="text-[11px] text-cf-dim mt-0.5">
                    Opens your phone&apos;s native Share Sheet directly into YouTube with no OAuth or daily API quota. Title &amp; description copy automatically.
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!videoBlob || loadingClip || sharingNative || uploading}
                  onClick={handleNativeShare}
                  className="shrink-0"
                >
                  {sharingNative ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Share2 className="w-3.5 h-3.5 text-cf-accent" />
                  )}
                  Share MP4
                </Button>
              </div>

              {/* OAuth Client ID Config */}
              <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <label className="text-[11px] font-semibold text-cf-text inline-flex items-center gap-1.5">
                    <KeyRound className="w-3.5 h-3.5 text-cf-accent" />
                    Google OAuth Web Client ID
                  </label>
                  {tokenValid ? (
                    <span className="px-2 py-0.5 rounded-full bg-cf-moss border border-cf-accent/45 text-[10px] font-mono text-cf-accent">
                      Connected
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setShowSetupGuide((v) => !v)}
                      className="inline-flex items-center gap-1 text-[10px] text-cf-accent hover:underline cursor-pointer"
                    >
                      Free 1-time setup
                      {showSetupGuide ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </button>
                  )}
                </div>

                <div className="flex flex-col sm:flex-row gap-2">
                  <input
                    type="text"
                    value={clientId}
                    onChange={(e) => handleSaveClientId(e.target.value)}
                    placeholder="123456789-xxxx.apps.googleusercontent.com"
                    className="cf-input py-2 text-[11px] font-mono flex-1"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!clientId.trim() || authBusy || uploading}
                    onClick={handleConnectGoogle}
                    className="shrink-0"
                  >
                    {authBusy ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <CheckCircle2 className="w-3.5 h-3.5 text-cf-accent" />
                    )}
                    {tokenValid ? "Reconnect" : "Connect Google"}
                  </Button>
                </div>

                {showSetupGuide && (
                  <ol className="text-[11px] text-cf-muted space-y-1.5 list-decimal list-inside pt-1 border-t border-cf-border/60">
                    <li>
                      Open{" "}
                      <a
                        href="https://console.cloud.google.com/apis/library/youtube.googleapis.com"
                        target="_blank"
                        rel="noreferrer"
                        className="text-cf-accent hover:underline"
                      >
                        Google Cloud Console
                      </a>{" "}
                      (free) and enable <strong>YouTube Data API v3</strong>.
                    </li>
                    <li>
                      Configure <strong>OAuth consent screen</strong> (External → add your Gmail as a <strong>Test User</strong>).
                    </li>
                    <li>
                      Create Credentials → <strong>OAuth client ID → Web application</strong>. Add Authorized JavaScript origin:{" "}
                      <button
                        type="button"
                        onClick={() => copyText("origin", currentOrigin)}
                        className="px-1.5 py-0.5 rounded bg-cf-panel border border-cf-border font-mono text-[10px] text-cf-accent hover:border-cf-accent/50 cursor-pointer"
                        title="Click to copy origin URL"
                      >
                        {currentOrigin}
                      </button>{" "}
                      (and <code className="px-1 py-0.5 rounded bg-cf-panel text-[10px]">http://localhost:3000</code> for local testing).
                    </li>
                    <li>
                      Paste the Client ID above (saved locally in this browser), or set{" "}
                      <code className="px-1 py-0.5 rounded bg-cf-panel text-[10px]">NEXT_PUBLIC_YOUTUBE_CLIENT_ID</code> in Vercel.
                    </li>
                  </ol>
                )}
              </div>

              {uploading && (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] text-cf-muted">
                    <span>{uploadStage}</span>
                    <span className="font-mono text-cf-accent">{uploadPct}%</span>
                  </div>
                  <Progress value={uploadPct} />
                </div>
              )}

              {uploadError && (
                <div className="px-3 py-2.5 rounded-xl bg-cf-warn/10 border border-cf-warn/40 text-cf-warn text-[11px] flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>{uploadError}</span>
                </div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <div className="px-4 sm:px-5 py-3 border-t border-cf-border bg-cf-deep/75 flex items-center justify-end gap-2 shrink-0">
          <Button
            size="sm"
            variant="secondary"
            disabled={uploading}
            onClick={onClose}
          >
            {result ? "Done" : "Cancel"}
          </Button>
          {!result && (
            <Button
              size="sm"
              disabled={!videoBlob || loadingClip || uploading || !title.trim() || !clientId.trim()}
              onClick={handleUpload}
              className="!bg-red-500 hover:!bg-red-500/90 !text-white !shadow-none"
            >
              {uploading ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <UploadCloud className="w-3.5 h-3.5" />
              )}
              {uploading ? `Uploading ${uploadPct}%` : "Upload to YouTube"}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
};
