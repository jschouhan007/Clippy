"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  ArrowRight,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Copy,
  FileArchive,
  FolderOpen,
  ImagePlus,
  Layers,
  Link2,
  ListPlus,
  Loader2,
  Sparkles,
  Trash2,
  UploadCloud,
  Wand2,
} from "lucide-react";
import { api } from "@/lib/api";
import { CACHE_KEYS, cacheGet, cacheSet } from "@/lib/workspaceCache";
import {
  Studio3BatchQueueItem,
  Studio3Capabilities,
  Studio3Job,
  Studio3Language,
  Studio3Mode,
  Studio3PresetId,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ScrollControls } from "@/components/ui/ScrollControls";
import { useStudio } from "@/components/providers/StudioProvider";

const DEFAULT_PRESETS: { id: Studio3PresetId; name: string; feel: string }[] = [
  { id: "recap_narrator", name: "Recap Narrator", feel: "Third-person, fast-paced hook & payoff" },
  { id: "pov", name: "POV", feel: "Second-person 'You wake up inside...' immersion" },
  { id: "villain", name: "Villain / Anti-Hero", feel: "Dark, cold, calculated confidence" },
  { id: "hype", name: "Hype", feel: "Power-up reveals & revenge moments" },
  { id: "emotional", name: "Emotional", feel: "Slow, soft delivery with heavier music" },
  { id: "comedy", name: "Comedy", feel: "Casual, witty & sarcastic" },
  { id: "mystery", name: "Mystery", feel: "Questions first, answers at the twist" },
];

export default function Studio3HubPage() {
  const router = useRouter();
  const { toast } = useStudio();

  const [caps, setCaps] = useState<Studio3Capabilities | null>(null);
  const [jobs, setJobs] = useState<Studio3Job[]>([]);
  const [loading, setLoading] = useState(true);

  const [chapterUrl, setChapterUrl] = useState("");
  const [projectName, setProjectName] = useState("");
  const [mode, setMode] = useState<Studio3Mode>("studio");
  const [preset, setPreset] = useState<Studio3PresetId>("recap_narrator");
  const [durationSec, setDurationSec] = useState<number>(45);
  const [language, setLanguage] = useState<Studio3Language>("en");
  const [enableUpscale, setEnableUpscale] = useState(false);
  const [enableBubbleRemoval, setEnableBubbleRemoval] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [dragActive, setDragActive] = useState(false);

  const [batchUrlsText, setBatchUrlsText] = useState("");
  const [batchItems, setBatchItems] = useState<Studio3BatchQueueItem[]>([]);
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [groupBySeries, setGroupBySeries] = useState(true);
  const [perfStats, setPerfStats] = useState<{
    by_preset: { preset: string; videos: number; avg_views: number; avg_retention_pct: number }[];
    by_pack: { preset_pack_id: string; videos: number; avg_views: number; avg_retention_pct: number }[];
  } | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);

  const refreshData = async () => {
    const cachedJobs = await cacheGet<Studio3Job[]>(CACHE_KEYS.studio3Jobs);
    if (cachedJobs?.value?.length) {
      setJobs((prev) => (prev.length === 0 ? cachedJobs.value : prev));
    }
    try {
      const [c, j, b, pf] = await Promise.all([
        api.getStudio3Config().catch(() => null),
        api.listStudio3Jobs().catch(() => null),
        api.getStudio3BatchQueue().catch(() => ({ items: [] })),
        api.getStudio3PerformanceLog().catch(() => null),
      ]);
      if (c) setCaps(c);
      if (j) {
        setJobs(j);
        cacheSet(CACHE_KEYS.studio3Jobs, j);
      }
      setBatchItems(b.items || []);
      if (pf) setPerfStats({ by_preset: pf.by_preset, by_pack: pf.by_pack });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refreshData();
    const onReconnect = () => refreshData();
    window.addEventListener("clipcat:backend-reconnected", onReconnect);
    return () => window.removeEventListener("clipcat:backend-reconnected", onReconnect);
  }, []);

  useEffect(() => {
    if (!batchItems.some((it) => it.status === "queued" || it.status === "running")) return;
    const t = setInterval(() => {
      api
        .getStudio3BatchQueue()
        .then((res) => setBatchItems(res.items || []))
        .catch(() => {});
    }, 3000);
    return () => clearInterval(t);
  }, [batchItems]);

  const currentSettingsPayload = () => ({
    mode,
    preset,
    target_duration_sec: durationSec,
    language,
    voice_id: "male_deep",
    voice_engine: "auto",
    voice_speed: 1.04,
    voice_pitch_semitones: 0,
    voice_mode: "single_narrator" as const,
    loop_ending: false,
    aspect_ratio: "9:16" as const,
    preset_pack_id: "action_hype",
    enable_upscale: enableUpscale,
    enable_bubble_removal: enableBubbleRemoval,
    custom_instruction: "",
  });

  const handleEnqueueBatch = async () => {
    const urls = batchUrlsText
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (urls.length === 0) {
      toast.error("Paste one or more chapter URLs (one per line).");
      return;
    }
    setBatchSubmitting(true);
    try {
      const res = await api.enqueueStudio3Batch({
        urls,
        preset,
        preset_pack_id: "action_hype",
        language,
        target_duration_sec: durationSec,
        auto_render: mode === "auto",
      });
      setBatchItems(res.items || []);
      setBatchUrlsText("");
      toast.success(`Queued ${urls.length} chapter(s) sequentially`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Batch queue failed");
    } finally {
      setBatchSubmitting(false);
    }
  };

  const handleFetchFromUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = chapterUrl.trim();
    if (!cleaned) {
      toast.error("Paste a manhwa chapter URL or drop chapter files below.");
      return;
    }
    setSubmitting(true);
    try {
      const created = await api.createStudio3Job({
        name: projectName.trim() || undefined,
        source_url: cleaned,
        start_fetch: true,
        settings: currentSettingsPayload(),
      });
      toast.success("Chapter job started — opening Studio 3 workspace");
      router.push(`/studio-3/${created.job_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to start chapter fetch");
    } finally {
      setSubmitting(false);
    }
  };

  const handleManualFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;
    setUploadingFiles(true);
    try {
      const created = await api.createStudio3Job({
        name: projectName.trim() || files[0].name.replace(/\.[^.]+$/, ""),
        source_url: null,
        start_fetch: false,
        settings: currentSettingsPayload(),
      });
      await api.uploadStudio3Files(created.job_id, files, true);
      toast.success(`Loaded panels into ${created.name}`);
      router.push(`/studio-3/${created.job_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Manual upload failed");
    } finally {
      setUploadingFiles(false);
    }
  };

  const handleDeleteJob = async (jobId: string, e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    try {
      await api.deleteStudio3Job(jobId);
      setJobs((prev) => prev.filter((j) => j.job_id !== jobId));
      toast.success("Deleted Studio 3 project");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to delete project");
    }
  };

  const presets = caps?.presets?.length ? caps.presets : DEFAULT_PRESETS;

  return (
    <div className="space-y-7 cf-animate-enter">
      {/* Studio 3 Hero */}
      <div className="cf-hero-card">
        <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2 max-w-3xl">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-cf-moss border border-cf-accent/40 text-[11px] font-semibold text-cf-accent uppercase tracking-wider">
              <BookOpen className="w-3 h-3" />
              Creator Studio No. 3 · Manhwa Story Studio
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold tracking-[-0.03em] text-cf-text">
              Chapter Link to Narrated 9:16 Story Reel
            </h1>
            <p className="text-sm text-cf-muted leading-relaxed">
              Paste a manhwa chapter URL (or drop images, a folder, ZIP, or PDF), review panels in reading order, and build narrated vertical shorts reusing ClipCat&apos;s voices, FFmpeg GPU renderer &amp; SendToPhone PWA.
            </p>
          </div>

          {caps && (
            <div className="flex flex-wrap gap-2 text-[11px] font-mono shrink-0">
              <span className="px-2.5 py-1 rounded-lg bg-cf-deep border border-cf-border text-cf-muted">
                OCR: <strong className="text-cf-text">{caps.models.ocr}</strong>
              </span>
              <span className="px-2.5 py-1 rounded-lg bg-cf-deep border border-cf-border text-cf-muted">
                Voices: <strong className="text-cf-text">{caps.voices.length} personas</strong>
              </span>
            </div>
          )}
        </div>
      </div>

      {/* Main Ingestion & Setup Card */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-2 p-6 space-y-5">
          <form onSubmit={handleFetchFromUrl} className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
                <Link2 className="w-4 h-4 text-cf-accent" />
                1. Paste Chapter Link
              </h2>
              <div className="inline-flex rounded-xl bg-cf-deep p-1 border border-cf-border text-xs">
                <button
                  type="button"
                  onClick={() => setMode("studio")}
                  className={`px-3 py-1 rounded-lg font-medium transition ${
                    mode === "studio"
                      ? "bg-cf-raised text-cf-accent border border-cf-accent/40"
                      : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  Studio Mode
                </button>
                <button
                  type="button"
                  onClick={() => setMode("auto")}
                  className={`px-3 py-1 rounded-lg font-medium transition ${
                    mode === "auto"
                      ? "bg-cf-raised text-cf-accent border border-cf-accent/40"
                      : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  Auto Mode
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="sm:col-span-2">
                <label className="cf-label">Chapter URL (http / https)</label>
                <input
                  type="url"
                  value={chapterUrl}
                  onChange={(e) => setChapterUrl(e.target.value)}
                  placeholder="https://mangak.io/titles/.../chapter-1"
                  className="cf-input text-sm"
                  disabled={submitting || uploadingFiles}
                />
              </div>
              <div>
                <label className="cf-label">Project Title (optional)</label>
                <input
                  type="text"
                  value={projectName}
                  onChange={(e) => setProjectName(e.target.value)}
                  placeholder="Auto from chapter"
                  className="cf-input text-sm"
                  disabled={submitting || uploadingFiles}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label className="cf-label">Storytelling Preset</label>
                <select
                  value={preset}
                  onChange={(e) => setPreset(e.target.value as Studio3PresetId)}
                  className="cf-input text-xs"
                >
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="cf-label">Target Length</label>
                <select
                  value={durationSec}
                  onChange={(e) => setDurationSec(Number(e.target.value))}
                  className="cf-input text-xs"
                >
                  <option value={30}>30 seconds</option>
                  <option value={45}>45 seconds</option>
                  <option value={60}>60 seconds</option>
                  <option value={90}>90 seconds</option>
                </select>
              </div>
              <div>
                <label className="cf-label">Narration &amp; Caption Language</label>
                <select
                  value={language}
                  onChange={(e) => setLanguage(e.target.value as Studio3Language)}
                  className="cf-input text-xs"
                >
                  <option value="en">English</option>
                  <option value="hi">Hindi (हिन्दी)</option>
                  <option value="hinglish">Hinglish (Roman + Mix)</option>
                </select>
              </div>
            </div>

            {/* Optional Heavy Panel Processing Toggles */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
              <label className="flex items-start gap-2.5 p-3 rounded-xl border border-cf-border bg-cf-deep/70 cursor-pointer hover:border-cf-accent/40">
                <input
                  type="checkbox"
                  checked={enableUpscale}
                  onChange={(e) => setEnableUpscale(e.target.checked)}
                  className="mt-0.5 accent-[#c1fb79]"
                />
                <div className="text-xs">
                  <div className="font-semibold text-cf-text">Local AI Panel Upscaling</div>
                  <div className="text-[11px] text-cf-dim">Optional enhancement for low-res panels (extra CPU/RAM)</div>
                </div>
              </label>

              <label className="flex items-start gap-2.5 p-3 rounded-xl border border-cf-border bg-cf-deep/70 cursor-pointer hover:border-cf-accent/40">
                <input
                  type="checkbox"
                  checked={enableBubbleRemoval}
                  onChange={(e) => setEnableBubbleRemoval(e.target.checked)}
                  className="mt-0.5 accent-[#c1fb79]"
                />
                <div className="text-xs">
                  <div className="font-semibold text-cf-text">Bubble Text Removal</div>
                  <div className="text-[11px] text-cf-dim">Optional speech-bubble clean pass (originals preserved)</div>
                </div>
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <p className="text-[11px] text-cf-dim">
                Uses static HTML first, headless Chromium for lazy JS readers, and never bypasses logins or anti-bot gates.
              </p>
              <Button type="submit" disabled={submitting || uploadingFiles}>
                {submitting ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Starting Fetch...
                  </>
                ) : (
                  <>
                    <Wand2 className="w-4 h-4" />
                    Fetch Chapter Panels
                  </>
                )}
              </Button>
            </div>
          </form>
        </Card>

        {/* Manual Upload Fallback Card */}
        <Card className="p-6 flex flex-col justify-between space-y-4">
          <div className="space-y-2">
            <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
              <UploadCloud className="w-4 h-4 text-cf-accent" />
              2. Manual Upload Fallback
            </h2>
            <p className="text-xs text-cf-muted leading-relaxed">
              Site blocked or already saved locally? Drop chapter images, a folder, a <code className="text-cf-text">.zip</code>, or a <code className="text-cf-text">.pdf</code>. Panels sort naturally in reading order.
            </p>
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              if (e.dataTransfer.files?.length) {
                handleManualFiles(e.dataTransfer.files);
              }
            }}
            className={`rounded-2xl border-2 border-dashed p-6 text-center transition space-y-3 ${
              dragActive
                ? "border-cf-accent bg-cf-moss/40"
                : "border-cf-border bg-cf-deep/60 hover:border-cf-accent/50"
            }`}
          >
            {uploadingFiles ? (
              <div className="py-4 space-y-2 text-xs text-cf-muted">
                <Loader2 className="w-6 h-6 animate-spin text-cf-accent mx-auto" />
                <p>Importing &amp; validating panels...</p>
              </div>
            ) : (
              <>
                <FileArchive className="w-7 h-7 text-cf-accent mx-auto" />
                <div className="text-xs font-medium text-cf-text">
                  Drop JPG / PNG / WebP / ZIP / PDF here
                </div>
                <div className="flex flex-wrap justify-center gap-2 pt-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <ImagePlus className="w-3.5 h-3.5" />
                    Select Files / ZIP / PDF
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => folderInputRef.current?.click()}
                  >
                    <FolderOpen className="w-3.5 h-3.5" />
                    Select Folder
                  </Button>
                </div>
              </>
            )}

            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/*,.zip,.pdf"
              className="hidden"
              onChange={(e) => e.target.files && handleManualFiles(e.target.files)}
            />
            <input
              ref={folderInputRef}
              type="file"
              multiple
              // @ts-expect-error webkitdirectory is supported on Chromium/Edge on Windows
              webkitdirectory=""
              className="hidden"
              onChange={(e) => e.target.files && handleManualFiles(e.target.files)}
            />
          </div>
        </Card>
      </div>

      {/* Saved Studio 3 Projects */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold uppercase tracking-wider text-cf-muted flex items-center gap-2">
            <Layers className="w-4 h-4 text-cf-accent" />
            Recent Manhwa Chapter Jobs ({jobs.length})
          </h2>
        </div>

        {loading ? (
          <Card className="p-8 text-center text-xs text-cf-muted">
            <Loader2 className="w-5 h-5 animate-spin text-cf-accent mx-auto mb-2" />
            Loading Studio 3 projects...
          </Card>
        ) : jobs.length === 0 ? (
          <Card className="p-10 text-center text-xs text-cf-muted space-y-2 border-dashed">
            <Sparkles className="w-6 h-6 text-cf-dim mx-auto" />
            <p className="text-sm font-semibold text-cf-text">No Studio 3 chapters yet</p>
            <p>Paste a chapter URL above or drop local images/ZIP/PDF to create your first manhwa project.</p>
          </Card>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center justify-end gap-1.5">
              <div className="inline-flex p-0.5 rounded-lg bg-cf-deep border border-cf-border text-[11px]">
                <button
                  type="button"
                  onClick={() => setGroupBySeries(true)}
                  className={`px-2.5 py-1 rounded-md font-medium cursor-pointer ${
                    groupBySeries ? "bg-cf-raised text-cf-accent" : "text-cf-muted"
                  }`}
                >
                  By Series
                </button>
                <button
                  type="button"
                  onClick={() => setGroupBySeries(false)}
                  className={`px-2.5 py-1 rounded-md font-medium cursor-pointer ${
                    !groupBySeries ? "bg-cf-raised text-cf-accent" : "text-cf-muted"
                  }`}
                >
                  All Chapters
                </button>
              </div>
            </div>

            {(() => {
              const renderJobCard = (job: Studio3Job) => {
                const keptCount = job.panels.filter((p) => p.kept).length;
                const isErr = job.status === "failed";
                const isDone = job.status === "done";
                return (
                  <Link key={job.job_id} href={`/studio-3/${job.job_id}`}>
                    <Card className="p-4 h-full flex flex-col justify-between gap-3 hover:border-cf-accent/55 transition cursor-pointer group">
                      <div className="space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <h3 className="text-sm font-bold text-cf-text truncate group-hover:text-cf-accent transition">
                              {job.name}
                            </h3>
                            <div className="text-[11px] font-mono text-cf-dim truncate">
                              {job.source_url || "Manual chapter upload"}
                            </div>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={async (e) => {
                                e.preventDefault();
                                e.stopPropagation();
                                try {
                                  const dup = await api.duplicateStudio3Job(job.job_id);
                                  setJobs((prev) => [dup, ...prev]);
                                  toast.success(`Duplicated "${job.name}"`);
                                } catch (err) {
                                  toast.error(err instanceof Error ? err.message : "Duplicate failed");
                                }
                              }}
                              className="p-1.5 rounded-lg text-cf-dim hover:text-cf-accent hover:bg-cf-deep"
                              title="Duplicate job"
                            >
                              <Copy className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={(e) => handleDeleteJob(job.job_id, e)}
                              className="p-1.5 rounded-lg text-cf-dim hover:text-cf-error hover:bg-cf-deep"
                              title="Delete job"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
                          <span
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border ${
                              isErr
                                ? "bg-cf-error/10 border-cf-error/40 text-cf-error"
                                : isDone
                                ? "bg-cf-moss border-cf-accent/35 text-cf-accent"
                                : "bg-cf-deep border-cf-border text-cf-muted"
                            }`}
                          >
                            {isErr ? (
                              <AlertCircle className="w-3 h-3" />
                            ) : isDone ? (
                              <CheckCircle2 className="w-3 h-3" />
                            ) : (
                              <Loader2 className="w-3 h-3 animate-spin" />
                            )}
                            {job.status}
                          </span>
                          <span className="text-cf-muted">
                            {keptCount}/{job.panels.length} panels
                          </span>
                          <span className="text-cf-dim uppercase">{job.settings.language}</span>
                        </div>
                      </div>

                      <div className="flex items-center justify-between text-xs pt-2 border-t border-cf-border/60 text-cf-muted">
                        <span className="truncate">{job.stage_message}</span>
                        <ArrowRight className="w-3.5 h-3.5 text-cf-accent shrink-0" />
                      </div>
                    </Card>
                  </Link>
                );
              };

              if (!groupBySeries) {
                return (
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                    {jobs.map(renderJobCard)}
                  </div>
                );
              }

              const groups = new Map<string, Studio3Job[]>();
              for (const j of jobs) {
                const rawTitle = (j.source_attribution?.title || j.name || "Untitled Series")
                  .replace(/\b(?:chapter|ch\.?|ep\.?|episode)\s*\d+.*$/i, "")
                  .trim() || "Untitled Series";
                const list = groups.get(rawTitle) || [];
                list.push(j);
                groups.set(rawTitle, list);
              }

              return Array.from(groups.entries()).map(([seriesName, items]) => (
                <div key={seriesName} className="space-y-2.5">
                  <div className="flex items-center justify-between gap-2 px-1">
                    <div className="text-xs font-bold uppercase tracking-wider text-cf-accent flex items-center gap-1.5">
                      <BookOpen className="w-3.5 h-3.5" />
                      {seriesName}
                    </div>
                    <span className="text-[11px] font-mono text-cf-dim">
                      {items.length} chapter{items.length === 1 ? "" : "s"}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                    {items.map(renderJobCard)}
                  </div>
                </div>
              ));
            })()}
          </div>
        )}
      </div>

      {/* Batch Chapter Queue & Performance Leaderboard (Section 10) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-bold uppercase tracking-wider text-cf-text flex items-center gap-2">
              <ListPlus className="w-4 h-4 text-cf-accent" />
              Sequential Batch Queue
            </h2>
            <span className="text-[11px] font-mono text-cf-dim">{batchItems.length} total</span>
          </div>
          <textarea
            rows={3}
            value={batchUrlsText}
            onChange={(e) => setBatchUrlsText(e.target.value)}
            placeholder={"Paste multiple chapter links (1 per line)...\nhttps://example.com/ch-1\nhttps://example.com/ch-2"}
            className="cf-input text-xs p-2.5"
          />
          <Button size="sm" onClick={handleEnqueueBatch} disabled={batchSubmitting}>
            {batchSubmitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ListPlus className="w-3.5 h-3.5" />}
            Queue Chapters One-By-One
          </Button>
          {batchItems.length > 0 && (
            <div className="space-y-1.5 max-h-40 overflow-y-auto pt-1">
              {[...batchItems].reverse().slice(0, 8).map((it) => (
                <div key={it.id} className="flex items-center justify-between gap-2 p-2 rounded-lg bg-cf-deep border border-cf-border text-[11px] font-mono">
                  <span className="truncate flex-1 text-cf-muted">{it.url}</span>
                  <span className="text-cf-accent shrink-0">{it.status}</span>
                  {it.job_id && (
                    <Link href={`/studio-3/${it.job_id}`} className="text-cf-text underline shrink-0">
                      Open
                    </Link>
                  )}
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <h2 className="text-xs font-bold uppercase tracking-wider text-cf-text flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-cf-accent" />
            Preset &amp; Hook Performance Log
          </h2>
          {!perfStats || perfStats.by_preset.length === 0 ? (
            <p className="text-xs text-cf-muted py-4">
              Log your views &amp; retention inside any project&apos;s Effects &amp; Export tab to see which presets &amp; hooks perform best.
            </p>
          ) : (
            <div className="space-y-2 text-xs">
              {perfStats.by_preset.map((row) => (
                <div key={row.preset} className="flex items-center justify-between p-2 rounded-lg bg-cf-deep border border-cf-border font-mono">
                  <span className="text-cf-text font-semibold">{row.preset} ({row.videos} vids)</span>
                  <span className="text-cf-accent">{row.avg_views.toLocaleString()} avg views · {row.avg_retention_pct}% ret</span>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>

      <ScrollControls />
    </div>
  );
}
