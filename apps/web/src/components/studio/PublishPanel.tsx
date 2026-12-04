"use client";

import React, { useEffect, useState } from "react";
import {
  Archive,
  Share2,
  KeyRound,
  Upload,
  CheckCircle2,
  AlertCircle,
  ExternalLink,
  Trash2,
  Loader2,
} from "lucide-react";
import { api } from "@/lib/api";
import { CandidateClip, PublishRecord, RenderJob } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

interface PublishPanelProps {
  projectId: string;
  latestJob: RenderJob | null;
  clips: CandidateClip[];
}

type AccountMap = Record<
  string,
  {
    connected: boolean;
    account_label: string;
    token_preview: string;
    ig_user_id: string;
  }
>;

const PLATFORMS = [
  {
    id: "youtube_shorts",
    name: "YouTube Shorts",
    hint: "Uses YouTube Data API v3 OAuth Bearer token",
  },
  {
    id: "tiktok",
    name: "TikTok",
    hint: "Uses TikTok Content Posting v2 OAuth token",
  },
  {
    id: "instagram_reels",
    name: "Instagram Reels",
    hint: "Uses Instagram Graph API token + IG User ID",
  },
];

export const PublishPanel: React.FC<PublishPanelProps> = ({
  projectId,
  latestJob,
  clips,
}) => {
  const { toast } = useStudio();
  const [accounts, setAccounts] = useState<AccountMap>({});
  const [history, setHistory] = useState<PublishRecord[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editingPlatform, setEditingPlatform] = useState<string | null>(null);
  const [accountLabel, setAccountLabel] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [igUserId, setIgUserId] = useState("");
  const [savingAccount, setSavingAccount] = useState(false);

  const [selectedClipIdx, setSelectedClipIdx] = useState(0);
  const [targetPlatform, setTargetPlatform] = useState("youtube_shorts");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("shorts, viral, clipcat");
  const [privacyStatus, setPrivacyStatus] = useState("private");
  const [publicVideoUrl, setPublicVideoUrl] = useState("");
  const [publishing, setPublishing] = useState(false);

  const [titleEdited, setTitleEdited] = useState(false);

  const loadData = async () => {
    try {
      setLoadError(null);
      const [acc, hist] = await Promise.all([
        api.getPublishAccounts(),
        api.getPublishHistory(projectId),
      ]);
      setAccounts(acc);
      setHistory(hist);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load publish accounts and history";
      setLoadError(msg);
      toast.error(msg);
    }
  };

  useEffect(() => {
    loadData();
  }, [projectId]);

  useEffect(() => {
    if (titleEdited) return;
    const manifestClip =
      latestJob?.manifest?.clips?.[selectedClipIdx] ||
      latestJob?.manifest?.variants?.[selectedClipIdx];
    const targetClipId = manifestClip?.clip_id || latestJob?.manifest?.clip_id;
    const match =
      clips.find((c) => c.id === targetClipId) ||
      clips[selectedClipIdx];
    if (match) {
      setTitle((match.text || manifestClip?.label || "Viral Highlight").slice(0, 72));
    } else if (manifestClip?.label) {
      setTitle(manifestClip.label.slice(0, 72));
    }
  }, [selectedClipIdx, latestJob, clips, titleEdited]);

  const handleSaveToken = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingPlatform || !accessToken.trim()) return;
    setSavingAccount(true);
    try {
      await api.savePublishAccount({
        platform: editingPlatform,
        account_label: accountLabel.trim() || `${editingPlatform} Channel`,
        access_token: accessToken.trim(),
        ig_user_id: igUserId.trim(),
      });
      toast.success(`Connected ${editingPlatform} token locally!`);
      setEditingPlatform(null);
      setAccessToken("");
      setIgUserId("");
      setAccountLabel("");
      loadData();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save token");
    } finally {
      setSavingAccount(false);
    }
  };

  const handleDisconnect = async (platform: string) => {
    try {
      await api.disconnectPublishAccount(platform);
      toast.info(`Disconnected ${platform}`);
      loadData();
    } catch {
      toast.error("Failed to disconnect");
    }
  };

  const handlePublish = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!latestJob || latestJob.status !== "done" || !latestJob.output_paths?.length) {
      toast.error("Render at least one finished clip first before publishing.");
      return;
    }
    setPublishing(true);
    try {
      const manifestClip =
        latestJob.manifest?.clips?.[selectedClipIdx] ||
        latestJob.manifest?.variants?.[selectedClipIdx];
      const rec = await api.publishClip({
        project_id: projectId,
        job_id: latestJob.id,
        clip_index: selectedClipIdx,
        clip_id: manifestClip?.clip_id || latestJob.manifest?.clip_id,
        platform: targetPlatform,
        title: title.trim() || "ClipCat AI Highlight",
        description: description.trim(),
        tags: tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        privacy_status: privacyStatus,
        public_video_url: publicVideoUrl.trim() || undefined,
      });
      if (rec.status === "published") {
        toast.success(`Published to ${targetPlatform}!`);
      } else {
        toast.error(rec.error || `Publish ended with status: ${rec.status}`);
      }
      loadData();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Publish failed");
    } finally {
      setPublishing(false);
    }
  };

  const hasDoneRender = Boolean(
    latestJob && latestJob.status === "done" && latestJob.output_paths?.length
  );

  return (
    <div className="space-y-6">
      {/* Social Bundle ZIP Download */}
      <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-cf-accent/35 bg-cf-moss/55">
        <div className="flex items-start gap-3">
          <div className="p-2.5 rounded-lg bg-cf-raised border border-cf-accent/30 text-cf-accent shrink-0">
            <Archive className="w-5 h-5" />
          </div>
          <div>
            <h3 className="text-sm font-semibold tracking-tight text-cf-text">
              One-Click Social Export Bundle (.ZIP)
            </h3>
            <p className="text-xs text-cf-muted mt-0.5">
              Packages all rendered clips, burned metadata manifest, and SRT transcripts into a ready-to-post archive.
            </p>
          </div>
        </div>
        {hasDoneRender && latestJob ? (
          <a
            href={api.getExportZipUrl(latestJob.id)}
            download={`clipcat_bundle_${latestJob.id.slice(0, 8)}.zip`}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs font-semibold whitespace-nowrap transition-colors"
          >
            <Archive className="w-4 h-4" />
            Download Social ZIP ({latestJob.output_paths.length} clips)
          </a>
        ) : (
          <span className="text-xs font-mono text-cf-dim italic">
            Render clips first to enable ZIP export
          </span>
        )}
      </Card>

      {/* Connected Accounts Grid */}
      {loadError && (
        <div className="rounded-lg border border-cf-error/40 bg-cf-error/10 px-4 py-2.5 flex items-center justify-between gap-3 text-xs text-cf-error">
          <span>{loadError}</span>
          <Button size="sm" variant="secondary" onClick={loadData}>
            Retry
          </Button>
        </div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {PLATFORMS.map((p) => {
          const acc = accounts[p.id];
          const connected = acc?.connected;
          return (
            <Card key={p.id} className="p-4 flex flex-col justify-between gap-3">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold tracking-tight text-cf-text">
                    {p.name}
                  </span>
                  {connected ? (
                    <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent">
                      <CheckCircle2 className="w-3 h-3" /> Connected
                    </span>
                  ) : (
                    <span className="cf-badge-mono bg-cf-deep border-cf-border text-cf-dim">
                      Not Linked
                    </span>
                  )}
                </div>
                <p className="text-[11px] text-cf-muted mt-1">{p.hint}</p>
                {connected && acc && (
                  <div className="mt-2 text-[11px] text-cf-text font-mono bg-cf-deep px-2.5 py-1 rounded border border-cf-border truncate">
                    {acc.account_label} · {acc.token_preview}
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2 pt-1">
                <Button
                  size="sm"
                  variant={connected ? "secondary" : "primary"}
                  className="flex-1"
                  onClick={() => setEditingPlatform(p.id)}
                >
                  <KeyRound className="w-3.5 h-3.5" />
                  {connected ? "Update Token" : "Connect Account"}
                </Button>
                {connected && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => handleDisconnect(p.id)}
                    title="Remove local token"
                    className="text-cf-dim hover:text-cf-error hover:bg-cf-error/10"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </Button>
                )}
              </div>
            </Card>
          );
        })}
      </div>

      {/* Inline Token Connection Form */}
      {editingPlatform && (
        <Card className="p-5 border-cf-accent/40 bg-cf-moss/40">
          <form onSubmit={handleSaveToken} className="space-y-4">
            <div className="flex items-center justify-between pb-2 border-b border-cf-border">
              <h4 className="text-sm font-semibold text-cf-text">
                Save Local OAuth Token ·{" "}
                <span className="font-mono text-cf-accent">
                  {editingPlatform.toUpperCase()}
                </span>
              </h4>
              <button
                type="button"
                onClick={() => setEditingPlatform(null)}
                className="text-xs text-cf-muted hover:text-cf-text transition-colors"
              >
                Cancel
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="cf-label">Account / Channel Label</label>
                <input
                  type="text"
                  placeholder="e.g. Main Shorts Channel"
                  value={accountLabel}
                  onChange={(e) => setAccountLabel(e.target.value)}
                  className="cf-input text-xs"
                />
              </div>
              <div>
                <label className="cf-label">
                  Access Token (Stored Locally in SQLite)
                </label>
                <input
                  type="password"
                  required
                  placeholder="Paste OAuth Bearer token..."
                  value={accessToken}
                  onChange={(e) => setAccessToken(e.target.value)}
                  className="cf-input text-xs font-mono"
                />
              </div>
              {editingPlatform === "instagram_reels" && (
                <div className="md:col-span-2">
                  <label className="cf-label">Instagram Business User ID</label>
                  <input
                    type="text"
                    required
                    placeholder="1784140..."
                    value={igUserId}
                    onChange={(e) => setIgUserId(e.target.value)}
                    className="cf-input text-xs font-mono"
                  />
                </div>
              )}
            </div>
            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={savingAccount}>
                {savingAccount && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Save Local Credentials
              </Button>
            </div>
          </form>
        </Card>
      )}

      {/* Direct Publish Form */}
      <Card className="p-5 space-y-4">
        <div className="flex items-center gap-2 pb-3 border-b border-cf-border">
          <Share2 className="w-4 h-4 text-cf-accent" />
          <h3 className="text-sm font-semibold tracking-tight text-cf-text">
            Direct Social Upload
          </h3>
        </div>

        <form onSubmit={handlePublish} className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="cf-label">Rendered Clip</label>
            <select
              value={selectedClipIdx}
              onChange={(e) => setSelectedClipIdx(parseInt(e.target.value, 10))}
              disabled={!hasDoneRender}
              className="cf-select text-xs font-mono"
            >
              {hasDoneRender && latestJob ? (
                latestJob.output_paths.map((_, i) => (
                  <option key={i} value={i}>
                    Clip #{i + 1} (
                    {latestJob.manifest?.variants?.[i]?.label ||
                      latestJob.manifest?.clips?.[i]?.clip_id ||
                      "render"}
                    )
                  </option>
                ))
              ) : (
                <option value={0}>No finished render job yet</option>
              )}
            </select>
          </div>

          <div>
            <label className="cf-label">Destination Platform</label>
            <select
              value={targetPlatform}
              onChange={(e) => setTargetPlatform(e.target.value)}
              className="cf-select text-xs"
            >
              <option value="youtube_shorts">YouTube Shorts</option>
              <option value="tiktok">TikTok</option>
              <option value="instagram_reels">Instagram Reels</option>
            </select>
          </div>

          <div className="md:col-span-2">
            <label className="cf-label">Post Title</label>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => {
                setTitleEdited(true);
                setTitle(e.target.value);
              }}
              placeholder="Attention-grabbing hook title..."
              className="cf-input text-xs"
            />
          </div>

          <div className="md:col-span-2">
            <label className="cf-label">Caption / Description</label>
            <textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Add commentary and call-to-action..."
              className="cf-input text-xs"
            />
          </div>

          <div>
            <label className="cf-label">Hashtags (comma separated)</label>
            <input
              type="text"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              className="cf-input text-xs font-mono"
            />
          </div>

          <div>
            <label className="cf-label">Visibility</label>
            <select
              value={privacyStatus}
              onChange={(e) => setPrivacyStatus(e.target.value)}
              className="cf-select text-xs"
            >
              <option value="private">Private / Draft</option>
              <option value="unlisted">Unlisted</option>
              <option value="public">Public</option>
            </select>
          </div>

          {targetPlatform === "instagram_reels" && (
            <div className="md:col-span-2">
              <label className="cf-label">
                Public HTTPS Video URL (Required by Instagram Graph API)
              </label>
              <input
                type="url"
                value={publicVideoUrl}
                onChange={(e) => setPublicVideoUrl(e.target.value)}
                placeholder="https://your-host/clip.mp4"
                className="cf-input text-xs font-mono"
              />
            </div>
          )}

          <div className="md:col-span-2 flex justify-end pt-1">
            <Button type="submit" disabled={!hasDoneRender || publishing}>
              {publishing ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Upload className="w-4 h-4" />
              )}
              Upload to {targetPlatform}
            </Button>
          </div>
        </form>
      </Card>

      {/* Publish History */}
      {history.length > 0 && (
        <Card className="p-5 space-y-3">
          <h4 className="cf-label mb-0">Recent Publish Activity</h4>
          <div className="divide-y divide-cf-border">
            {history.map((rec) => (
              <div
                key={rec.id}
                className="py-3 flex items-center justify-between gap-4 text-xs"
              >
                <div className="min-w-0">
                  <div className="font-semibold text-cf-text truncate">
                    {rec.title}
                  </div>
                  <div className="text-[11px] font-mono text-cf-dim mt-0.5">
                    {rec.platform.toUpperCase()} ·{" "}
                    {rec.created_at
                      ? new Date(rec.created_at).toLocaleString()
                      : ""}
                  </div>
                  {rec.error && (
                    <div className="text-[11px] font-mono text-cf-error mt-0.5">
                      {rec.error}
                    </div>
                  )}
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {rec.status === "published" ? (
                    <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent">
                      <CheckCircle2 className="w-3 h-3" /> Published
                    </span>
                  ) : (
                    <span className="cf-badge-mono bg-cf-error/10 border-cf-error/35 text-cf-error">
                      <AlertCircle className="w-3 h-3" /> {rec.status}
                    </span>
                  )}
                  {rec.remote_url && (
                    <a
                      href={rec.remote_url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-cf-accent hover:underline inline-flex items-center gap-1 font-medium"
                    >
                      View <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
};
