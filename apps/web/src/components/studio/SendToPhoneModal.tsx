"use client";

import React, { useEffect, useState } from "react";
import { upload } from "@vercel/blob/client";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";

interface StorageProbeResponse {
  usedBytes: number;
  limitBytes: number;
  guardBytes: number;
  clipCount: number;
  ttlDays: number;
  oldestClips: { id: string; title: string; sizeBytes: number; createdAt: string }[];
  error?: string;
}

export interface SendToPhoneTarget {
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

async function sha256HexFromBlob(blob: Blob): Promise<string> {
  const buf = await blob.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function makeClipId(jobId: string, idx: number): string {
  const suffix = Math.random().toString(36).slice(2, 8);
  const safeJob = jobId.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 12) || "clip";
  return `${safeJob}_${idx}_${Date.now().toString(36)}_${suffix}`;
}

export const SendToPhoneModal: React.FC<{
  target: SendToPhoneTarget;
  onClose: () => void;
}> = ({ target, onClose }) => {
  const [title, setTitle] = useState(target.title);
  const [caption, setCaption] = useState(target.defaultCaption || "");

  const [preparing, setPreparing] = useState(true);
  const [localBlob, setLocalBlob] = useState<Blob | null>(null);
  const [sha256, setSha256] = useState<string>("");
  const [pwaUrl, setPwaUrl] = useState<string | null>(null);
  const [configured, setConfigured] = useState<boolean>(true);
  const [storage, setStorage] = useState<StorageProbeResponse | null>(null);
  const [prepError, setPrepError] = useState<string | null>(null);

  const [confirmCleanup, setConfirmCleanup] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const [uploadStage, setUploadStage] = useState<string>("");
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadedSuccess, setUploadedSuccess] = useState(false);

  const loadClipAndStorage = async () => {
    setPreparing(true);
    setPrepError(null);
    setConfirmCleanup(false);
    try {
      const mp4SrcUrl = target.videoUrlOverride || api.getDownloadUrl(target.jobId, target.clipIndex);
      const [statusRes, videoRes] = await Promise.all([
        fetch("/api/send-to-phone/status", { cache: "no-store" }),
        fetch(mp4SrcUrl, { cache: "no-store" }),
      ]);

      const statusData = (await statusRes.json()) as {
        configured: boolean;
        pwaUrl: string | null;
      };
      setConfigured(Boolean(statusData.configured));
      setPwaUrl(statusData.pwaUrl);

      if (!videoRes.ok) {
        throw new Error(`Could not read rendered MP4 (${videoRes.status})`);
      }
      const mp4Blob = await videoRes.blob();
      const hash = await sha256HexFromBlob(mp4Blob);
      setLocalBlob(mp4Blob);
      setSha256(hash);

      if (statusData.configured) {
        const stRes = await fetch("/api/send-to-phone/storage", { cache: "no-store" });
        const stJson = (await stRes.json()) as StorageProbeResponse;
        if (!stRes.ok) {
          throw new Error(stJson.error || `Storage check failed (${stRes.status})`);
        }
        setStorage(stJson);
      }
    } catch (err) {
      setPrepError(err instanceof Error ? err.message : "Failed to prepare clip");
    } finally {
      setPreparing(false);
    }
  };

  useEffect(() => {
    loadClipAndStorage();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target.jobId, target.clipIndex]);

  const incomingBytes = localBlob?.size || 0;
  const projectedBytes = (storage?.usedBytes || 0) + incomingBytes;
  const guardLimit = storage?.guardBytes || 900 * 1024 * 1024;
  const wouldExceedGuard = Boolean(storage && incomingBytes > 0 && projectedBytes > guardLimit);

  const runDirectUpload = async () => {
    if (!localBlob || !configured) return;
    setUploading(true);
    setUploadError(null);
    setUploadPct(2);
    setUploadStage(
      localBlob.size > 100 * 1024 * 1024
        ? "Uploading byte-identical MP4 via multipart client transfer..."
        : "Uploading byte-identical MP4 directly to Vercel Blob..."
    );

    try {
      const clipId = makeClipId(target.jobId, target.clipIndex);
      const mp4File = new File([localBlob], `${clipId}.mp4`, { type: "video/mp4" });
      const useMultipart = mp4File.size > 100 * 1024 * 1024;

      const blobRes = await upload(`clips/${clipId}.mp4`, mp4File, {
        access: "public",
        handleUploadUrl: "/api/send-to-phone/upload-token",
        multipart: useMultipart,
        contentType: "video/mp4",
        onUploadProgress: ({ percentage }) => {
          setUploadPct(Math.min(92, Math.max(4, Math.round(percentage))));
        },
      });

      let uploadedCoverUrl: string | undefined;
      if (target.coverUrlOverride) {
        try {
          const covRes = await fetch(target.coverUrlOverride, { cache: "no-store" });
          if (covRes.ok) {
            const covBlob = await covRes.blob();
            const covFile = new File([covBlob], `${clipId}_cover.jpg`, { type: "image/jpeg" });
            const covUp = await upload(`clips/${clipId}_cover.jpg`, covFile, {
              access: "public",
              handleUploadUrl: "/api/send-to-phone/upload-token",
              contentType: "image/jpeg",
            });
            uploadedCoverUrl = covUp.url;
          }
        } catch {
          // Cover upload is optional bonus metadata
        }
      }

      setUploadPct(97);
      setUploadStage("Saving caption & SHA-256 manifest...");
      const regRes = await fetch("/api/send-to-phone/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: clipId,
          title: title.trim() || target.title,
          caption: caption.trim(),
          videoUrl: blobRes.url,
          videoPathname: blobRes.pathname,
          sizeBytes: mp4File.size,
          sha256,
          sourceStudio: target.sourceStudio,
          coverUrl: uploadedCoverUrl,
          postPack: target.postPackText,
        }),
      });
      if (!regRes.ok) {
        const j = (await regRes.json().catch(() => ({}))) as { error?: string };
        throw new Error(j.error || "Failed to save clip manifest");
      }

      setUploadPct(100);
      setUploadStage("Uploaded! Open SendToPhone on your Android device.");
      setUploadedSuccess(true);
      setConfirmCleanup(false);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const handleStartUploadClick = () => {
    if (wouldExceedGuard && !confirmCleanup) {
      setConfirmCleanup(true);
      return;
    }
    runDirectUpload();
  };

  const handleDeleteOldestAndUpload = async () => {
    if (!localBlob) return;
    setCleaning(true);
    setUploadError(null);
    try {
      const res = await fetch("/api/send-to-phone/storage", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ incomingBytes: localBlob.size }),
      });
      const data = (await res.json()) as {
        remainingUsedBytes?: number;
        error?: string;
      };
      if (!res.ok) {
        throw new Error(data.error || "Failed to delete oldest clips");
      }
      setStorage((prev) =>
        prev
          ? {
              ...prev,
              usedBytes: data.remainingUsedBytes ?? prev.usedBytes,
            }
          : prev
      );
      setConfirmCleanup(false);
      await runDirectUpload();
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Could not clean old clips");
    } finally {
      setCleaning(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-2xl border border-cf-border bg-cf-panel p-5 space-y-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 pb-3 border-b border-cf-border">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-cf-moss border border-cf-accent/35 text-cf-accent">
              <Smartphone className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-cf-text">Send to Phone</h3>
              <p className="text-[11px] text-cf-muted">
                Direct byte-identical MP4 upload · Zero transcoding
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-cf-muted hover:text-cf-text hover:bg-cf-raised"
            aria-label="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {preparing ? (
          <div className="py-10 text-center space-y-2 text-xs text-cf-muted">
            <Loader2 className="w-5 h-5 animate-spin text-cf-accent mx-auto" />
            <p>Reading original MP4 &amp; computing SHA-256...</p>
          </div>
        ) : prepError ? (
          <div className="space-y-3">
            <div className="p-3 rounded-xl bg-cf-error/10 border border-cf-error/40 text-xs text-cf-error">
              {prepError}
            </div>
            <Button size="sm" variant="secondary" onClick={loadClipAndStorage} className="w-full">
              <RefreshCw className="w-3.5 h-3.5" /> Retry Check
            </Button>
          </div>
        ) : !configured ? (
          <div className="space-y-3 text-xs">
            <div className="p-3.5 rounded-xl bg-cf-deep border border-cf-border space-y-2">
              <p className="font-semibold text-cf-text">SendToPhone PWA Not Configured Yet</p>
              <p className="text-cf-muted leading-relaxed">
                Deploy the standalone{" "}
                <code className="px-1 py-0.5 rounded bg-cf-panel text-cf-accent">SendToPhone/</code>{" "}
                folder to Vercel Hobby, then set{" "}
                <code className="px-1 py-0.5 rounded bg-cf-panel text-cf-text">
                  SEND_TO_PHONE_PWA_URL
                </code>{" "}
                and{" "}
                <code className="px-1 py-0.5 rounded bg-cf-panel text-cf-text">
                  SEND_TO_PHONE_SECRET
                </code>{" "}
                in <code className="px-1 py-0.5 rounded bg-cf-panel text-cf-text">apps/web/.env.local</code>{" "}
                (or root <code className="px-1 py-0.5 rounded bg-cf-panel text-cf-text">.env</code>).
              </p>
            </div>
            <Button size="sm" variant="secondary" onClick={onClose} className="w-full">
              Close
            </Button>
          </div>
        ) : (
          <div className="space-y-3.5 text-xs">
            {/* Clip File Summary */}
            <div className="p-3 rounded-xl bg-cf-deep border border-cf-border space-y-1.5">
              <div className="flex items-center justify-between font-mono text-[11px]">
                <span className="text-cf-text font-semibold">
                  Size: {formatMb(incomingBytes)}
                  {incomingBytes > 100 * 1024 * 1024 ? " (Multipart >100MB)" : ""}
                </span>
                {storage && (
                  <span className="text-cf-muted flex items-center gap-1">
                    <HardDrive className="w-3 h-3 text-cf-accent" />
                    Cloud: {formatMb(storage.usedBytes)} / 1.00 GB
                  </span>
                )}
              </div>
              <div className="flex items-center gap-1.5 text-[10px] font-mono text-cf-accent">
                <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate">SHA-256: {sha256}</span>
              </div>
            </div>

            {!uploadedSuccess && (
              <>
                <div>
                  <label className="cf-label">Clip Title</label>
                  <input
                    type="text"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    disabled={uploading || cleaning}
                    className="cf-input text-xs"
                    placeholder="My Viral Reel"
                  />
                </div>
                <div>
                  <label className="cf-label">Instagram Caption (Optional)</label>
                  <textarea
                    rows={3}
                    value={caption}
                    onChange={(e) => setCaption(e.target.value)}
                    disabled={uploading || cleaning}
                    className="cf-input p-2.5 text-xs"
                    placeholder="Write or paste your Instagram Reel caption + hashtags..."
                  />
                </div>
              </>
            )}

            {/* 900 MB Storage Guard Warning */}
            {confirmCleanup && storage && (
              <div className="p-3.5 rounded-xl border border-cf-warn/50 bg-cf-warn/10 space-y-2.5">
                <div className="flex items-start gap-2 text-cf-warn font-semibold">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>
                    Storage Guard: Uploading {formatMb(incomingBytes)} would reach{" "}
                    {formatMb(projectedBytes)} (above 900 MB safety cap).
                  </span>
                </div>
                <p className="text-[11px] text-cf-muted leading-snug">
                  Delete the oldest cloud clip(s) to stay inside the 1 GB Vercel Blob free tier? Your PC originals are never touched.
                </p>
                {storage.oldestClips.length > 0 && (
                  <div className="text-[10px] font-mono text-cf-dim space-y-0.5 max-h-20 overflow-y-auto">
                    {storage.oldestClips.slice(0, 4).map((oc) => (
                      <div key={oc.id} className="truncate">
                        • {oc.title} ({formatMb(oc.sizeBytes)})
                      </div>
                    ))}
                  </div>
                )}
                <div className="flex items-center gap-2 pt-1">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setConfirmCleanup(false)}
                    disabled={cleaning}
                    className="flex-1"
                  >
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleDeleteOldestAndUpload}
                    disabled={cleaning}
                    className="flex-1"
                  >
                    {cleaning ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Trash2 className="w-3.5 h-3.5" />
                    )}
                    Delete Oldest &amp; Upload
                  </Button>
                </div>
              </div>
            )}

            {/* Upload Progress */}
            {uploading && (
              <div className="space-y-1.5 p-3 rounded-xl bg-cf-deep border border-cf-border">
                <div className="flex items-center justify-between text-[11px] font-mono">
                  <span className="text-cf-text truncate">{uploadStage}</span>
                  <span className="text-cf-accent font-bold shrink-0">{uploadPct}%</span>
                </div>
                <Progress value={uploadPct} max={100} />
              </div>
            )}

            {/* Failure + Retry */}
            {uploadError && (
              <div className="p-3 rounded-xl bg-cf-error/10 border border-cf-error/40 space-y-2 text-cf-error">
                <p>{uploadError}</p>
                <Button size="sm" variant="secondary" onClick={runDirectUpload} className="w-full">
                  <RefreshCw className="w-3.5 h-3.5" /> Retry Upload
                </Button>
              </div>
            )}

            {/* Success */}
            {uploadedSuccess ? (
              <div className="p-3.5 rounded-xl bg-cf-moss border border-cf-accent/40 space-y-3">
                <div className="flex items-center gap-2 text-cf-accent font-semibold">
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                  <span>Clip Ready on Your Phone!</span>
                </div>
                <p className="text-[11px] text-cf-muted">
                  Open SendToPhone on Android, tap the clip to download + verify SHA-256, and hit{" "}
                  <strong>Share to Instagram</strong>. Auto-deletes from cloud after{" "}
                  {storage?.ttlDays || 7} days.
                </p>
                <div className="flex items-center gap-2">
                  {pwaUrl && (
                    <a
                      href={pwaUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-cf-accent text-cf-accent-ink font-semibold"
                    >
                      <ExternalLink className="w-3.5 h-3.5" /> Open PWA
                    </a>
                  )}
                  <Button size="sm" variant="secondary" onClick={onClose} className="flex-1">
                    Done
                  </Button>
                </div>
              </div>
            ) : (
              !confirmCleanup && (
                <div className="flex items-center gap-2 pt-1">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={onClose}
                    disabled={uploading}
                    className="flex-1"
                  >
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={handleStartUploadClick}
                    disabled={uploading || !localBlob}
                    className="flex-1"
                  >
                    {uploading ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <UploadCloud className="w-3.5 h-3.5" />
                    )}
                    {wouldExceedGuard ? "Review Storage (>900 MB)" : "Upload to Phone"}
                  </Button>
                </div>
              )
            )}
          </div>
        )}
      </div>
    </div>
  );
};
