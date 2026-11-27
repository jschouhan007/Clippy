"use client";

import React, { useEffect, useState } from "react";
import {
  BarChart3,
  Trophy,
  Eye,
  Heart,
  Sparkles,
  Plus,
  Trash2,
  Loader2,
  Clock,
} from "lucide-react";
import { api } from "@/lib/api";
import { AnalyticsSummary, ClipAnalyticsItem, Project } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

export default function AnalyticsPage() {
  const { toast } = useStudio();
  const [summary, setSummary] = useState<AnalyticsSummary | null>(null);
  const [records, setRecords] = useState<ClipAnalyticsItem[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);

  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState({
    project_id: "",
    clip_id: "clip_00",
    platform: "tiktok",
    caption_style: "bold_hook",
    visual_effect: "none",
    duration: "30",
    views: "1200",
    likes: "140",
    comments: "12",
    shares: "18",
    completion_rate: "0.72",
    is_winner: false,
    notes: "",
  });

  const loadAll = async () => {
    setLoading(true);
    try {
      const [sum, list, projs] = await Promise.all([
        api.getAnalyticsSummary(),
        api.listAnalytics(),
        api.listProjects(),
      ]);
      setSummary(sum);
      setRecords(list);
      setProjects(projs);
      if (projs.length > 0 && !form.project_id) {
        setForm((f) => ({ ...f, project_id: projs[0].id }));
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to load analytics");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleLog = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.project_id) {
      toast.error("Create and select a project first before logging clip metrics.");
      return;
    }
    try {
      await api.logAnalytics({
        project_id: form.project_id,
        clip_id: form.clip_id.trim() || "clip_00",
        platform: form.platform,
        caption_style: form.caption_style,
        visual_effect: form.visual_effect,
        duration: parseFloat(form.duration) || 30,
        views: parseInt(form.views, 10) || 0,
        likes: parseInt(form.likes, 10) || 0,
        comments: parseInt(form.comments, 10) || 0,
        shares: parseInt(form.shares, 10) || 0,
        completion_rate: parseFloat(form.completion_rate) || 0,
        is_winner: form.is_winner,
        notes: form.notes || undefined,
      });
      toast.success("Clip metrics saved! Viral ranker weights automatically updated.");
      setShowAdd(false);
      loadAll();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save metrics");
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await api.deleteAnalytics(id);
      setRecords((prev) => prev.filter((r) => r.id !== id));
      const sum = await api.getAnalyticsSummary();
      setSummary(sum);
      toast.info("Deleted metric record");
    } catch {
      toast.error("Failed to delete record");
    }
  };

  const platformEntries = summary ? Object.entries(summary.by_platform) : [];
  const maxViews = Math.max(
    1,
    ...platformEntries.map(([, v]) => v.views || v.score || 1)
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-5 border-b border-cf-border">
        <div>
          <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text flex items-center gap-2.5">
            <span className="p-2 rounded-lg bg-cf-raised border border-cf-border text-cf-accent">
              <BarChart3 className="w-5 h-5" />
            </span>
            Performance & Ranking Feedback
          </h1>
          <p className="text-sm text-cf-muted mt-1.5">
            Track real clip views, completion rates, and A/B winners. Winning durations & styles automatically boost future AI clip scoring.
          </p>
        </div>

        <Button onClick={() => setShowAdd((s) => !s)} className="self-start">
          <Plus className="w-4 h-4" />
          Log Clip Performance
        </Button>
      </div>

      {/* Log Analytics Form */}
      {showAdd && (
        <Card className="p-5 sm:p-6 border-cf-accent/35 bg-cf-moss/35">
          <form
            onSubmit={handleLog}
            className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4"
          >
            <div>
              <label className="cf-label">Project</label>
              <select
                value={form.project_id}
                onChange={(e) => setForm({ ...form, project_id: e.target.value })}
                className="cf-select text-xs"
              >
                {projects.length === 0 ? (
                  <option value="">No projects yet (create one first)</option>
                ) : (
                  projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label className="cf-label">Clip ID</label>
              <input
                type="text"
                value={form.clip_id}
                onChange={(e) => setForm({ ...form, clip_id: e.target.value })}
                className="cf-input text-xs font-mono"
              />
            </div>
            <div>
              <label className="cf-label">Platform</label>
              <select
                value={form.platform}
                onChange={(e) => setForm({ ...form, platform: e.target.value })}
                className="cf-select text-xs"
              >
                <option value="tiktok">TikTok</option>
                <option value="youtube_shorts">YouTube Shorts</option>
                <option value="instagram_reels">Instagram Reels</option>
                <option value="instagram_post">Instagram 1:1</option>
                <option value="twitter">Twitter / X</option>
                <option value="youtube">YouTube Landscape</option>
              </select>
            </div>
            <div>
              <label className="cf-label">Duration (sec)</label>
              <input
                type="number"
                step="0.5"
                value={form.duration}
                onChange={(e) => setForm({ ...form, duration: e.target.value })}
                className="cf-input text-xs font-mono tabular-nums"
              />
            </div>

            <div>
              <label className="cf-label">Views</label>
              <input
                type="number"
                value={form.views}
                onChange={(e) => setForm({ ...form, views: e.target.value })}
                className="cf-input text-xs font-mono tabular-nums"
              />
            </div>
            <div>
              <label className="cf-label">Likes</label>
              <input
                type="number"
                value={form.likes}
                onChange={(e) => setForm({ ...form, likes: e.target.value })}
                className="cf-input text-xs font-mono tabular-nums"
              />
            </div>
            <div>
              <label className="cf-label">Completion Rate (0–1)</label>
              <input
                type="number"
                step="0.05"
                min="0"
                max="1"
                value={form.completion_rate}
                onChange={(e) => setForm({ ...form, completion_rate: e.target.value })}
                className="cf-input text-xs font-mono tabular-nums"
              />
            </div>
            <div>
              <label className="cf-label">Caption Style Used</label>
              <select
                value={form.caption_style}
                onChange={(e) => setForm({ ...form, caption_style: e.target.value })}
                className="cf-select text-xs"
              >
                <option value="default">Active Pill</option>
                <option value="bold_hook">Bold Hook</option>
                <option value="hormozi">Hormozi Pop</option>
                <option value="mrbeast">MrBeast High-Energy</option>
                <option value="karaoke_yellow">Karaoke Yellow</option>
                <option value="karaoke_green">Karaoke Green</option>
                <option value="clean_white">Clean White</option>
                <option value="minimal">Minimal</option>
                <option value="podcast">Podcast</option>
              </select>
            </div>

            <div className="sm:col-span-2 lg:col-span-3">
              <label className="cf-label">Notes</label>
              <input
                type="text"
                placeholder="e.g. Hook outperformed original opening by 2.4x"
                value={form.notes}
                onChange={(e) => setForm({ ...form, notes: e.target.value })}
                className="cf-input text-xs"
              />
            </div>
            <div className="flex items-end justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-cf-text cursor-pointer select-none py-2">
                <input
                  type="checkbox"
                  checked={form.is_winner}
                  onChange={(e) => setForm({ ...form, is_winner: e.target.checked })}
                  className="cf-checkbox"
                />
                Mark A/B Winner
              </label>
              <Button type="submit" size="sm">
                Save Metrics
              </Button>
            </div>
          </form>
        </Card>
      )}

      {loading ? (
        <div className="py-16 flex justify-center">
          <Loader2 className="w-7 h-7 animate-spin text-cf-accent" />
        </div>
      ) : (
        <>
          {/* KPI Summary Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            <Card className="p-4 sm:p-5">
              <div className="flex items-center justify-between text-xs font-medium text-cf-muted">
                <span>Total Logged Views</span>
                <Eye className="w-4 h-4 text-cf-accent" />
              </div>
              <div className="text-2xl font-bold font-mono tabular-nums text-cf-text mt-2">
                {(summary?.total_views || 0).toLocaleString()}
              </div>
              <div className="text-[11px] font-mono text-cf-dim mt-1">
                Across {summary?.total_records || 0} tracked clips
              </div>
            </Card>

            <Card className="p-4 sm:p-5">
              <div className="flex items-center justify-between text-xs font-medium text-cf-muted">
                <span>Total Engagement (Likes)</span>
                <Heart className="w-4 h-4 text-cf-error" />
              </div>
              <div className="text-2xl font-bold font-mono tabular-nums text-cf-text mt-2">
                {(summary?.total_likes || 0).toLocaleString()}
              </div>
              <div className="text-[11px] font-mono text-cf-dim mt-1">
                Avg completion:{" "}
                {summary?.avg_completion_rate != null
                  ? `${Math.round(summary.avg_completion_rate * 100)}%`
                  : "N/A"}
              </div>
            </Card>

            <Card className="p-4 sm:p-5">
              <div className="flex items-center justify-between text-xs font-medium text-cf-muted">
                <span>Top Winning Style</span>
                <Trophy className="w-4 h-4 text-cf-accent" />
              </div>
              <div className="text-lg font-bold tracking-tight text-cf-text mt-2 capitalize">
                {summary?.top_caption_style?.replace("_", " ") || "Default"}
              </div>
              <div className="text-[11px] font-mono text-cf-dim mt-1">
                Top platform: {summary?.top_platform || "N/A"}
              </div>
            </Card>

            <Card className="p-4 sm:p-5 border-cf-accent/35 bg-cf-moss">
              <div className="flex items-center justify-between text-xs text-cf-accent font-semibold">
                <span>Active AI Ranking Bias</span>
                <Sparkles className="w-4 h-4" />
              </div>
              <div className="text-lg font-bold font-mono tabular-nums text-cf-text mt-2 flex items-center gap-1.5">
                <Clock className="w-4 h-4 text-cf-accent" />
                {summary?.preferred_duration
                  ? `${summary.preferred_duration.toFixed(0)}s Target`
                  : "Learning..."}
              </div>
              <div className="text-[11px] text-cf-muted mt-1">
                Boosts future viral suggestions matching winning length
              </div>
            </Card>
          </div>

          {/* Breakdown Chart + Records */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <Card className="p-5 space-y-4">
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                Performance by Platform
              </h3>
              {platformEntries.length === 0 ? (
                <p className="text-xs text-cf-dim py-6 text-center">
                  No platform data logged yet.
                </p>
              ) : (
                <div className="space-y-3.5">
                  {platformEntries.map(([plat, stat]) => {
                    const pct = Math.min(
                      100,
                      Math.round(((stat.views || stat.score || 1) / maxViews) * 100)
                    );
                    return (
                      <div key={plat} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold capitalize text-cf-text">
                            {plat.replace("_", " ")}
                          </span>
                          <span className="text-cf-dim font-mono tabular-nums text-[11px]">
                            {stat.views.toLocaleString()} views · {stat.count} clips
                          </span>
                        </div>
                        <div className="h-2 rounded-full bg-cf-deep border border-cf-border/70 overflow-hidden">
                          <div
                            className="h-full rounded-full bg-cf-accent transition-all duration-300"
                            style={{ width: `${Math.max(8, pct)}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>

            <Card className="p-5 lg:col-span-2 space-y-4">
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                Logged Clips Ledger
              </h3>
              {records.length === 0 ? (
                <p className="text-xs text-cf-dim py-8 text-center">
                  No performance metrics recorded yet. Pick an A/B Winner in a project or click &ldquo;Log Clip Performance&rdquo;.
                </p>
              ) : (
                <div className="divide-y divide-cf-border">
                  {records.map((r) => (
                    <div
                      key={r.id}
                      className="py-3 flex items-center justify-between gap-4 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-cf-text">
                            {r.clip_id}
                          </span>
                          <span className="cf-badge-mono bg-cf-deep border-cf-border text-cf-muted capitalize">
                            {r.platform.replace("_", " ")}
                          </span>
                          {r.caption_style && (
                            <span className="cf-badge-mono bg-cf-raised border-cf-border text-cf-text">
                              {r.caption_style}
                            </span>
                          )}
                          {r.is_winner && (
                            <span className="cf-badge-mono bg-cf-moss border-cf-accent/35 text-cf-accent font-semibold">
                              <Trophy className="w-3 h-3" /> A/B Winner
                            </span>
                          )}
                        </div>
                        {r.notes && (
                          <p className="text-[11px] text-cf-muted mt-1 truncate">
                            {r.notes}
                          </p>
                        )}
                      </div>

                      <div className="flex items-center gap-4 shrink-0">
                        <div className="text-right font-mono tabular-nums">
                          <div className="font-semibold text-cf-text">
                            {r.views.toLocaleString()} views
                          </div>
                          <div className="text-[10px] text-cf-dim">
                            {r.likes} likes ·{" "}
                            {r.duration ? `${Math.round(r.duration)}s` : "—"}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleDelete(r.id)}
                          className="p-1.5 rounded-lg text-cf-dim hover:text-cf-error hover:bg-cf-error/10 transition-colors"
                          title="Delete record"
                          aria-label={`Delete metric for ${r.clip_id}`}
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
