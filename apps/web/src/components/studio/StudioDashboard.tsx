"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Plus,
  Video,
  Trash2,
  Clock,
  CheckCircle2,
  Loader2,
  AlertCircle,
  Search,
  Zap,
  BarChart3,
  Scissors,
  Cpu,
  Mic,
  BookOpen,
  ArrowRight,
  Sparkles,
} from "lucide-react";
import { api } from "@/lib/api";
import { CACHE_KEYS, cacheGet, cacheSet } from "@/lib/workspaceCache";
import { formatDurationHuman } from "@/lib/eta";
import { AnalyticsSummary, Project, ProviderStatus } from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useStudio } from "@/components/providers/StudioProvider";

export const StudioDashboard: React.FC = () => {
  const { toast } = useStudio();
  const [projects, setProjects] = useState<Project[]>([]);
  const [analytics, setAnalytics] = useState<AnalyticsSummary | null>(null);
  const [providerStatus, setProviderStatus] = useState<ProviderStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<
    "all" | "ready" | "processing" | "failed"
  >("all");

  const loadDashboard = async (silent = false) => {
    if (!silent) {
      setLoading(true);
      // Hydrate immediately from persistent IndexedDB cache so disconnects never blank the list
      const cached = await cacheGet<Project[]>(CACHE_KEYS.studio1Projects);
      if (cached?.value?.length) {
        setProjects((prev) => (prev.length === 0 ? cached.value : prev));
      }
    }
    try {
      const [projs, sum, status] = await Promise.all([
        api.listProjects(),
        api.getAnalyticsSummary().catch(() => null),
        api.getProviderStatus().catch(() => null),
      ]);
      setProjects(projs);
      cacheSet(CACHE_KEYS.studio1Projects, projs);
      if (sum) setAnalytics(sum);
      if (status) setProviderStatus(status);
    } catch (err) {
      if (!silent) {
        toast.error(err instanceof Error ? err.message : "Failed to load projects (showing cached list if available)");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadDashboard();
    const onReconnect = () => loadDashboard(true);
    window.addEventListener("clipcat:backend-reconnected", onReconnect);
    return () => window.removeEventListener("clipcat:backend-reconnected", onReconnect);
  }, []);

  useEffect(() => {
    const hasActive = projects.some(
      (p) => p.status === "downloading" || p.status === "processing"
    );
    if (!hasActive) return;
    const t = setInterval(() => loadDashboard(true), 3000);
    return () => clearInterval(t);
  }, [projects]);

  const estimateCardEta = (p: Project): string | null => {
    const prog = Math.max(0, Math.min(1, Number(p.progress ?? 0)));
    if (prog < 0.03 || !p.created_at) return prog < 0.03 ? "Estimating..." : null;
    const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(p.created_at.trim());
    const startMs = Date.parse(hasTz ? p.created_at.trim() : `${p.created_at.trim()}Z`);
    if (!Number.isFinite(startMs)) return null;
    const elapsedSec = Math.max(1, (Date.now() - startMs) / 1000);
    if (elapsedSec > 6 * 3600) return null;
    const remSec = Math.max(1, Math.round((elapsedSec * (1 - prog)) / prog));
    return `Est. ${formatDurationHuman(remSec)} left`;
  };

  const handleDelete = async (e: React.MouseEvent, id: string, name: string) => {
    e.preventDefault();
    e.stopPropagation();
    if (
      !confirm(
        `Delete project "${name}"? Your original source video will remain untouched.`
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
    <div className="space-y-7 cf-animate-enter">
      {/* Hero Header */}
      <div className="cf-hero-card">
        <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-5">
          <div className="space-y-2.5 max-w-2xl">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-cf-moss border border-cf-accent/40 text-[11px] font-semibold text-cf-accent uppercase tracking-wider">
              <Sparkles className="w-3 h-3" />
              ClipCat Creative Suite
            </div>
            <h1 className="text-2xl sm:text-4xl font-extrabold tracking-[-0.035em] text-cf-text leading-[1.12]">
              Turn Long Videos &amp; Manhwa Into Viral Shorts
            </h1>
            <p className="text-sm text-cf-muted leading-relaxed">
              Zero-cost, creator-first AI clipping, neural voiceover storytelling, and chapter-to-reel automation — running smoothly on PC, Colab/Kaggle GPU, and Android.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <Link href="/studio-3">
              <Button variant="secondary" size="lg">
                <BookOpen className="w-4 h-4 text-cf-accent" />
                Studio 3 · Manhwa
              </Button>
            </Link>
            <Link href="/projects/new">
              <Button size="lg">
                <Plus className="w-4 h-4" />
                Import &amp; Trim Video
              </Button>
            </Link>
          </div>
        </div>
      </div>

      {/* 3-Studio Quick Switcher */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <Link href="/projects/new" className="group">
          <Card hover className="p-4 flex items-center gap-3.5 h-full">
            <div className="w-10 h-10 rounded-2xl bg-cf-moss border border-cf-accent/40 flex items-center justify-center text-cf-accent shrink-0 group-hover:scale-105 transition-transform">
              <Scissors className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-xs font-bold text-cf-text group-hover:text-cf-accent transition-colors">
                Studio 1 · Viral Video Clips
              </div>
              <div className="text-[11px] text-cf-dim truncate">
                Auto-highlight, speaker reframe &amp; captions
              </div>
            </div>
            <ArrowRight className="w-4 h-4 text-cf-dim group-hover:text-cf-accent group-hover:translate-x-0.5 transition-all shrink-0" />
          </Card>
        </Link>
        <Link href="/studio-2" className="group">
          <Card hover className="p-4 flex items-center gap-3.5 h-full">
            <div className="w-10 h-10 rounded-2xl bg-emerald-500/15 border border-emerald-400/35 flex items-center justify-center text-emerald-400 shrink-0 group-hover:scale-105 transition-transform">
              <Mic className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-xs font-bold text-cf-text group-hover:text-emerald-400 transition-colors">
                Studio 2 · AI Narrator Reels
              </div>
              <div className="text-[11px] text-cf-dim truncate">
                Retention script + neural voiceover + cuts
              </div>
            </div>
            <ArrowRight className="w-4 h-4 text-cf-dim group-hover:text-emerald-400 group-hover:translate-x-0.5 transition-all shrink-0" />
          </Card>
        </Link>
        <Link href="/studio-3" className="group">
          <Card hover className="p-4 flex items-center gap-3.5 h-full">
            <div className="w-10 h-10 rounded-2xl bg-sky-500/15 border border-sky-400/35 flex items-center justify-center text-sky-400 shrink-0 group-hover:scale-105 transition-transform">
              <BookOpen className="w-4 h-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-xs font-bold text-cf-text group-hover:text-sky-400 transition-colors">
                Studio 3 · Manhwa Story Studio
              </div>
              <div className="text-[11px] text-cf-dim truncate">
                Chapter URL, Free Crop &amp; Hindi/EN narration
              </div>
            </div>
            <ArrowRight className="w-4 h-4 text-cf-dim group-hover:text-sky-400 group-hover:translate-x-0.5 transition-all shrink-0" />
          </Card>
        </Link>
      </div>

      {/* Hardware & Telemetry Bento Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
        <Card className="p-4 flex items-center justify-between gap-3">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wider text-cf-dim">
              Local Projects
            </div>
            <div className="text-2xl font-bold font-mono tabular-nums text-cf-text mt-1">
              {projects.length}
            </div>
            <div className="text-[11px] font-mono tabular-nums text-cf-accent mt-0.5">
              {readyCount} ready for clipping
            </div>
          </div>
          <div className="p-3 rounded-2xl bg-cf-raised border border-cf-border text-cf-accent shrink-0">
            <Video className="w-5 h-5" />
          </div>
        </Card>

        <Card className="p-4 flex items-center justify-between gap-3">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wider text-cf-dim">
              GPU Video Engine
            </div>
            <div className="text-sm font-bold font-mono text-cf-text mt-1.5">
              {providerStatus?.gpu_accelerated
                ? `${providerStatus.hw_encoder}`
                : "CPU Fallback"}
            </div>
            <div className="text-[11px] font-mono text-cf-dim mt-0.5">
              Decode: {providerStatus?.hw_decoder || "CPU"} · Encode: {providerStatus?.hw_encoder || "libx264"}
            </div>
          </div>
          <div className="p-3 rounded-2xl bg-cf-moss border border-cf-accent/35 text-cf-accent shrink-0">
            <Zap className="w-5 h-5" />
          </div>
        </Card>

        <Card className="p-4 flex items-center justify-between gap-3">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wider text-cf-dim">
              PC Anti-Freeze Guard
            </div>
            <div className="text-sm font-bold font-mono text-cf-text mt-1.5">
              {providerStatus?.cpu_thread_budget || 4} Threads Cap
            </div>
            <div className="text-[11px] font-mono text-cf-dim mt-0.5">
              Below-Normal OS Priority · 1 Job/Time
            </div>
          </div>
          <div className="p-3 rounded-2xl bg-cf-raised border border-cf-border text-cf-accent shrink-0">
            <Cpu className="w-5 h-5" />
          </div>
        </Card>

        <Card className="p-4 flex items-center justify-between gap-3">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-wider text-cf-dim">
              Local Whisper ASR
            </div>
            <div className="text-sm font-bold font-mono text-cf-text mt-1.5">
              {providerStatus?.whisper_model || "small"} (Offline)
            </div>
            <div className="text-[11px] font-mono text-cf-dim mt-0.5">
              {analytics ? `${analytics.total_records} logged clips` : "Zero cloud calls"}
            </div>
          </div>
          <div className="p-3 rounded-2xl bg-cf-raised border border-cf-border text-cf-accent shrink-0">
            <BarChart3 className="w-5 h-5" />
          </div>
        </Card>
      </div>

      {/* Filter & Search Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-cf-dim absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            placeholder="Search projects by title or ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="cf-input pl-10 rounded-full text-xs sm:text-sm"
          />
        </div>

        <div className="flex items-center gap-1 p-1 rounded-full bg-cf-panel/90 border border-cf-border">
          {(["all", "ready", "processing", "failed"] as const).map((st) => (
            <button
              key={st}
              type="button"
              onClick={() => setStatusFilter(st)}
              className={`px-3.5 py-1.5 rounded-full text-xs font-medium capitalize transition-all ${
                statusFilter === st
                  ? "bg-cf-raised text-cf-accent border border-cf-accent/40 font-semibold shadow-sm"
                  : "text-cf-muted hover:text-cf-text"
              }`}
            >
              {st}
            </button>
          ))}
        </div>
      </div>

      {/* Projects Grid */}
      {loading ? (
        <div className="py-20 flex flex-col items-center gap-2 text-cf-muted text-xs font-mono">
          <Loader2 className="w-7 h-7 animate-spin text-cf-accent" />
          <span>Loading workspace projects...</span>
        </div>
      ) : filtered.length === 0 ? (
        <Card className="p-12 text-center border-dashed border-cf-border bg-cf-panel/70 space-y-4">
          <div className="w-14 h-14 rounded-2xl bg-cf-moss border border-cf-accent/35 flex items-center justify-center mx-auto text-cf-accent">
            <Scissors className="w-6 h-6" />
          </div>
          <div className="space-y-1">
            <h3 className="text-base font-bold text-cf-text">
              {projects.length === 0 ? "Import Your First Local Video" : "No Matching Projects"}
            </h3>
            <p className="text-xs text-cf-muted max-w-md mx-auto">
              {projects.length === 0
                ? "Select any video file on your PC or paste a YouTube link, trim to the exact range you want, and generate captioned Shorts with AMD GPU acceleration."
                : "Try clearing your search or status filter."}
            </p>
          </div>
          {projects.length === 0 && (
            <Link href="/projects/new" className="inline-block">
              <Button size="lg">
                <Plus className="w-4 h-4" /> Import &amp; Trim Local Video
              </Button>
            </Link>
          )}
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filtered.map((p) => {
            const ready = isProjectReady(p.status);
            const failed = isProjectFailed(p.status);
            const active = p.status === "downloading" || p.status === "processing";
            return (
              <Link key={p.id} href={`/projects/${p.id}`} className="group block">
                <Card hover className="p-5 h-full flex flex-col justify-between gap-4">
                  <div className="space-y-3">
                    <div className="flex items-start justify-between gap-2.5">
                      <div className="flex items-start gap-3 min-w-0">
                        <div className="w-10 h-10 rounded-xl bg-cf-deep border border-cf-border flex items-center justify-center text-cf-accent shrink-0 group-hover:border-cf-accent/50 transition-colors">
                          <Video className="w-4 h-4" />
                        </div>
                        <div className="min-w-0">
                          <h3 className="text-sm font-bold text-cf-text truncate group-hover:text-cf-accent transition-colors">
                            {p.name}
                          </h3>
                          <span className="text-[11px] font-mono text-cf-dim block mt-0.5">
                            {p.id.slice(0, 8)}
                            {p.width && p.height ? ` · ${p.width}×${p.height}` : ""}
                            {p.fps ? ` · ${Math.round(p.fps)}fps` : ""}
                          </span>
                        </div>
                      </div>

                      <button
                        type="button"
                        onClick={(e) => handleDelete(e, p.id, p.name)}
                        className="p-1.5 rounded-full text-cf-dim hover:text-cf-error hover:bg-cf-error/10 transition-colors shrink-0"
                        title="Delete project"
                        aria-label={`Delete ${p.name}`}
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    {active && (
                      <div className="p-3 rounded-xl bg-cf-deep/80 border border-cf-border space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-[11px] font-mono text-cf-accent">
                          <span className="truncate">{p.stage_message || "Processing..."}</span>
                          <span className="shrink-0 font-bold">{Math.round((p.progress || 0) * 100)}%</span>
                        </div>
                        <Progress value={(p.progress || 0) * 100} max={100} />
                        {estimateCardEta(p) && (
                          <div className="text-[10px] font-mono text-cf-muted text-right">
                            {estimateCardEta(p)}
                          </div>
                        )}
                      </div>
                    )}

                    {failed && p.error && (
                      <div className="p-2.5 rounded-xl bg-cf-error/10 border border-cf-error/30 text-[11px] text-cf-error line-clamp-2">
                        {p.error}
                      </div>
                    )}
                  </div>

                  <div className="pt-3 border-t border-cf-border/70 flex items-center justify-between text-[11px] font-mono">
                    <div className="flex items-center gap-2">
                      <span className="inline-flex items-center gap-1 text-cf-muted">
                        <Clock className="w-3 h-3" /> {formatDuration(p.duration)}
                      </span>
                      {ready ? (
                        <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent">
                          <CheckCircle2 className="w-3 h-3" /> Ready
                        </span>
                      ) : failed ? (
                        <span className="cf-badge-mono bg-cf-error/10 border-cf-error/35 text-cf-error">
                          <AlertCircle className="w-3 h-3" /> Error
                        </span>
                      ) : (
                        <span className="cf-badge-mono bg-cf-raised border-cf-border text-cf-accent">
                          <Loader2 className="w-3 h-3 animate-spin" /> {p.status}
                        </span>
                      )}
                    </div>

                    <span className="inline-flex items-center gap-1 text-cf-accent font-semibold opacity-80 group-hover:opacity-100">
                      Open <ArrowRight className="w-3 h-3 group-hover:translate-x-0.5 transition-transform" />
                    </span>
                  </div>
                </Card>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
};
