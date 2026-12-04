"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Plus,
  Video,
  Trash2,
  Clock,
  CheckCircle2,
  Loader2,
  AlertCircle,
  Search,
  ListPlus,
  Zap,
  Sparkles,
  BarChart3,
  X,
  Lock,
  Shield,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { AnalyticsSummary, Project, ProviderStatus } from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";
import { AuthGuard } from "@/components/auth/AuthGuard";

function StudioDashboardContent() {
  const { toast, user } = useStudio();
  const router = useRouter();
  const [projects, setProjects] = useState<Project[]>([]);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [providerStatus, setProviderStatus] = useState<ProviderStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<
    "all" | "ready" | "processing" | "failed"
  >("all");

  const [showBatchModal, setShowBatchModal] = useState(false);
  const [batchText, setBatchText] = useState("");
  const [batchSubmitting, setBatchSubmitting] = useState(false);

  const hasToolAccess = Boolean(user?.is_admin || user?.entitlement?.has_access);

  const loadDashboard = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [projs, sum, status] = await Promise.all([
        api.listProjects(),
        api.getAnalyticsSummary().catch(() => null),
        api.getProviderStatus().catch(() => null),
      ]);
      setProjects(projs);
      if (sum) setAnalytics(sum);
      if (status) setProviderStatus(status);
    } catch (err) {
      if (!silent) {
        toast.error(err instanceof Error ? err.message : "Failed to load projects");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadDashboard();
  }, []);

  useEffect(() => {
    const hasActive = projects.some(
      (p) => p.status === "downloading" || p.status === "processing"
    );
    if (!hasActive) return;
    const t = setInterval(() => loadDashboard(true), 3000);
    return () => clearInterval(t);
  }, [projects]);

  const handleDelete = async (e: React.MouseEvent, id: string, name: string) => {
    e.preventDefault();
    e.stopPropagation();
    if (
      !confirm(
        `Delete project "${name}"? Source media in the project directory will remain untouched.`
      )
    )
      return;
    try {
      await api.deleteProject(id);
      setProjects((prev) => prev.filter((p) => p.id !== id));
      toast.info(`Deleted "${name}"`);
    } catch {
      toast.error("Failed to delete project");
    }
  };

  const handleBatchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const urls = batchText
      .split(/\r?\n/)
      .map((u) => u.trim())
      .filter((u) => u.startsWith("http"));
    if (urls.length === 0) {
      toast.error("Paste at least one valid http/https video URL (one per line).");
      return;
    }
    setBatchSubmitting(true);
    try {
      const created = await api.batchCreateProjectsFromUrls(urls);
      toast.success(`Queued ${created.length} video imports!`);
      setShowBatchModal(false);
      setBatchText("");
      loadDashboard(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 402) {
        toast.info(err.message);
        router.push("/plans");
        return;
      }
      toast.error(err instanceof Error ? err.message : "Batch import failed");
    } finally {
      setBatchSubmitting(false);
    }
  };

  const formatDuration = (sec?: number) => {
    if (!sec) return "—";
    const mins = Math.floor(sec / 60);
    const rem = Math.floor(sec % 60);
    return `${mins}:${rem.toString().padStart(2, "0")}`;
  };

  const isProjectReady = (st: string) => st === "ready" || st === "completed";
  const isProjectFailed = (st: string) => st === "failed" || st === "error";

  const filtered = projects.filter((p) => {
    const q = search.trim().toLowerCase();
    const matchesSearch =
      !q || p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q);
    if (!matchesSearch) return false;
    if (statusFilter === "all") return true;
    if (statusFilter === "ready") return isProjectReady(p.status);
    if (statusFilter === "processing") {
      return p.status === "downloading" || p.status === "processing";
    }
    return isProjectFailed(p.status);
  });

  const readyCount = projects.filter((p) => isProjectReady(p.status)).length;

  return (
    <div className="space-y-6">
      {/* Subscription Upgrade Gate Banner (for non-subscribed users) */}
      {user && !hasToolAccess && (
        <Card className="p-5 border-cf-accent/40 bg-cf-moss/65 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <Lock className="w-5 h-5 text-cf-accent shrink-0 mt-0.5" />
            <div>
              <h2 className="text-sm font-bold text-cf-text">
                {user.entitlement?.status === "pending_payment"
                  ? "Subscription Pending Activation"
                  : user.entitlement?.status === "quota_exceeded"
                  ? "Monthly Clip Quota Reached"
                  : "Activate a Plan to Start Clipping Videos"}
              </h2>
              <p className="text-xs text-cf-muted mt-0.5">
                {user.entitlement?.status === "pending_payment"
                  ? "Your plan request is waiting for admin activation, or redeem an instant activation code on the Plans page."
                  : "Choose a monthly Creator, Pro, or Agency subscription plan to upload videos, analyze hooks, and render viral Shorts."}
              </p>
            </div>
          </div>
          <Link href="/plans" className="shrink-0">
            <Button>
              <Sparkles className="w-4 h-4" />
              Choose Plan / Redeem Code
            </Button>
          </Link>
        </Card>
      )}

      {/* Admin Quick Banner */}
      {user?.is_admin && (
        <Card className="px-4 py-3 border-cf-accent/30 bg-cf-moss/40 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-cf-text">
            <Shield className="w-4 h-4 text-cf-accent" />
            <span>
              Signed in as <strong>Administrator ({user.email})</strong> · Unlimited Clipping Access Enabled
            </span>
          </div>
          <Link href="/admin">
            <Button size="sm" variant="secondary">
              <Shield className="w-3.5 h-3.5" /> Open Admin Dashboard
            </Button>
          </Link>
        </Card>
      )}

      {/* Studio Page Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-5 border-b border-cf-border">
        <div>
          <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text">
            Creator Studio Dashboard
          </h1>
          <p className="text-sm text-cf-muted mt-1">
            AI video clipping, active-speaker reframing, kinetic captions &amp; multi-platform export.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            variant="secondary"
            onClick={() => {
              if (!hasToolAccess) {
                router.push("/plans");
                return;
              }
              setShowBatchModal(true);
            }}
          >
            <ListPlus className="w-4 h-4" />
            Batch URL Import
          </Button>
          <Link href={hasToolAccess ? "/projects/new" : "/plans"}>
            <Button>
              <Plus className="w-4 h-4" />
              New Video Project
            </Button>
          </Link>
        </div>
      </div>

      {/* Bento Telemetry Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
        <Card className="p-4 flex items-center justify-between gap-3">
          <div>
            <div className="text-xs font-medium text-cf-muted">Your Projects</div>
            <div className="text-2xl font-bold font-mono tabular-nums text-cf-text mt-1">
              {projects.length}
            </div>
            <div className="text-[11px] font-mono tabular-nums text-cf-accent mt-0.5">
              {readyCount} ready for clipping
            </div>
          </div>
          <div className="p-2.5 rounded-lg bg-cf-raised border border-cf-border text-cf-accent shrink-0">
            <Video className="w-5 h-5" />
          </div>
        </Card>

        <Card className="p-4 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-xs font-medium text-cf-muted">Account Plan</div>
            <div className="text-lg font-bold font-mono text-cf-text mt-1 truncate">
              {user?.is_admin
                ? "Admin Unlimited"
                : user?.entitlement?.plan_name || "No Active Plan"}
            </div>
            <div className="text-[11px] font-mono text-cf-dim mt-0.5 truncate">
              {user?.is_admin
                ? "Unlimited renders & projects"
                : user?.entitlement?.has_access
                ? user.entitlement.clips_limit < 0
                  ? "Unlimited monthly clips"
                  : `${user.entitlement.clips_used} / ${user.entitlement.clips_limit} clips used`
                  : "Upgrade to unlock tools"}
            </div>
          </div>
          <div className="p-2.5 rounded-lg bg-cf-moss border border-cf-accent/35 text-cf-accent shrink-0">
            <Zap className="w-5 h-5" />
          </div>
        </Card>

        <Card className="p-4 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-xs font-medium text-cf-muted">AI Highlight Engine</div>
            <div className="text-lg font-bold font-mono text-cf-text mt-1 truncate">
              {providerStatus?.llm_model && providerStatus.llm_model !== "none"
                ? providerStatus.llm_model
                : "Whisper + Rule Ranker"}
            </div>
            <div className="text-[11px] font-mono text-cf-dim mt-0.5">
              {providerStatus?.gpu_accelerated
                ? `GPU ${providerStatus.hw_encoder}`
                : "Multi-core CPU"}
            </div>
          </div>
          <div className="p-2.5 rounded-lg bg-cf-raised border border-cf-border text-cf-accent shrink-0">
            <Sparkles className="w-5 h-5" />
          </div>
        </Card>

        <Link href="/analytics" className="block">
          <Card
            hover
            className="p-4 flex items-center justify-between gap-3 h-full bg-cf-moss/55 border-cf-accent/25"
          >
            <div>
              <div className="text-xs font-medium text-cf-muted">Tracked Views</div>
              <div className="text-2xl font-bold font-mono tabular-nums text-cf-text mt-1">
                {(analytics?.total_views || 0).toLocaleString()}
              </div>
              <div className="text-[11px] font-mono text-cf-accent mt-0.5">
                {analytics?.top_platform ? `Top: ${analytics.top_platform}` : "Open Analytics →"}
              </div>
            </div>
            <div className="p-2.5 rounded-lg bg-cf-raised border border-cf-accent/30 text-cf-accent shrink-0">
              <BarChart3 className="w-5 h-5" />
            </div>
          </Card>
        </Link>
      </div>

      {/* Filter & Search Toolbar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search projects by title or ID..."
            className="cf-input pl-9 py-2 text-xs sm:text-sm"
          />
        </div>

        <div className="inline-flex items-center gap-1 p-1 rounded-lg bg-cf-panel border border-cf-border self-start sm:self-auto">
          {(["all", "ready", "processing", "failed"] as const).map((st) => (
            <button
              key={st}
              type="button"
              onClick={() => setStatusFilter(st)}
              className={`px-3 py-1 rounded-md text-xs font-medium capitalize border transition-colors ${
                statusFilter === st
                  ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                  : "border-transparent text-cf-muted hover:text-cf-text hover:bg-cf-raised/50"
              }`}
            >
              {st}
            </button>
          ))}
        </div>
      </div>

      {/* Projects Grid */}
      {loading ? (
        <div className="flex justify-center py-20">
          <Loader2 className="w-7 h-7 animate-spin text-cf-accent" />
        </div>
      ) : filtered.length === 0 ? (
        <Card className="p-12 text-center border-dashed border-cf-border bg-cf-panel/70">
          <Video className="w-9 h-9 text-cf-dim mx-auto mb-3" />
          <h3 className="text-base font-semibold tracking-tight text-cf-text">
            No matching projects
          </h3>
          <p className="text-xs text-cf-muted mt-1 mb-5 max-w-md mx-auto">
            {projects.length === 0
              ? "Import a YouTube URL or upload a local MP4/MKV file to start generating viral shorts."
              : "Try clearing your search or status filter."}
          </p>
          <Link href={hasToolAccess ? "/projects/new" : "/plans"}>
            <Button size="sm">
              <Plus className="w-4 h-4" />
              {hasToolAccess ? "Create First Project" : "Choose a Plan to Start"}
            </Button>
          </Link>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((project) => (
            <Link key={project.id} href={`/projects/${project.id}`} className="group block">
              <Card hover className="p-4 sm:p-5 h-full flex flex-col justify-between gap-4 relative">
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <span
                      className={`cf-badge-mono uppercase ${
                        isProjectReady(project.status)
                          ? "bg-cf-moss text-cf-accent border-cf-accent/30"
                          : isProjectFailed(project.status)
                          ? "bg-cf-error/10 text-cf-error border-cf-error/30"
                          : "bg-cf-raised text-cf-text border-cf-border"
                      }`}
                    >
                      {isProjectReady(project.status) ? (
                        <CheckCircle2 className="w-3 h-3" />
                      ) : isProjectFailed(project.status) ? (
                        <AlertCircle className="w-3 h-3" />
                      ) : (
                        <Loader2 className="w-3 h-3 animate-spin text-cf-accent" />
                      )}
                      {project.status}
                    </span>

                    <button
                      type="button"
                      onClick={(e) => handleDelete(e, project.id, project.name)}
                      className="p-1.5 rounded-lg text-cf-dim hover:text-cf-error hover:bg-cf-error/10 transition-colors"
                      title="Delete project"
                      aria-label={`Delete ${project.name}`}
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <h3 className="text-base font-semibold tracking-[-0.015em] text-cf-text group-hover:text-cf-accent transition-colors mt-3 line-clamp-2">
                    {project.name}
                  </h3>
                  <p className="text-[11px] font-mono tabular-nums text-cf-dim mt-1">
                    {project.id.slice(0, 8)} ·{" "}
                    {project.width && project.height
                      ? `${project.width}×${project.height}`
                      : project.stage_message || "Importing"}
                  </p>
                  {(project.status === "downloading" || project.status === "processing") && (
                    <div className="mt-2.5 space-y-1">
                      <div className="flex items-center justify-between text-[10px] font-mono text-cf-muted">
                        <span className="truncate">{project.stage_message || "Downloading..."}</span>
                        <span className="text-cf-accent font-semibold tabular-nums">
                          {Math.round((project.progress || 0) * 100)}%
                        </span>
                      </div>
                      <Progress value={(project.progress || 0) * 100} max={100} />
                    </div>
                  )}
                  {isProjectFailed(project.status) && project.error && (
                    <p className="text-[10px] font-mono text-cf-error mt-1.5 line-clamp-2">
                      {project.error}
                    </p>
                  )}
                </div>

                <div className="pt-3 border-t border-cf-border flex items-center justify-between text-xs text-cf-muted">
                  <span className="inline-flex items-center gap-1.5 font-mono tabular-nums">
                    <Clock className="w-3.5 h-3.5 text-cf-dim" />
                    {formatDuration(project.duration)}
                  </span>
                  <span className="font-medium text-cf-accent group-hover:translate-x-0.5 transition-transform">
                    Open Studio →
                  </span>
                </div>
              </Card>
            </Link>
          ))}
        </div>
      )}

      {/* Batch URL Modal */}
      {showBatchModal && (
        <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-cf-panel border border-cf-border rounded-xl max-w-lg w-full overflow-hidden shadow-2xl">
            <div className="px-5 py-3.5 border-b border-cf-border flex items-center justify-between bg-cf-deep/70">
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                Batch Import Video URLs
              </h3>
              <button
                type="button"
                onClick={() => setShowBatchModal(false)}
                className="p-1 rounded-md text-cf-dim hover:text-cf-text hover:bg-cf-raised transition-colors"
                aria-label="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleBatchSubmit} className="p-5 space-y-4">
              <div>
                <label className="cf-label">
                  Paste YouTube / Twitch / Podcast URLs (one URL per line)
                </label>
                <textarea
                  rows={5}
                  required
                  placeholder={
                    "https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/watch?v=..."
                  }
                  value={batchText}
                  onChange={(e) => setBatchText(e.target.value)}
                  className="cf-input font-mono text-xs"
                />
              </div>
              <div className="flex justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => setShowBatchModal(false)}
                >
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={batchSubmitting}>
                  {batchSubmitting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  Queue Batch Import
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default function StudioDashboardPage() {
  return (
    <AuthGuard requireSubscription>
      <StudioDashboardContent />
    </AuthGuard>
  );
}
