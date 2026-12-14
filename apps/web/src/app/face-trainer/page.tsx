"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ScanFace,
  Sparkles,
  CheckCircle2,
  AlertTriangle,
  ShieldCheck,
  Loader2,
  ChevronLeft,
  ChevronRight,
  RotateCcw,
  Trash2,
  Ban,
  Eye,
  Plus,
  Layers,
  Film,
} from "lucide-react";
import { api } from "@/lib/api";
import {
  AnnotatedFaceBox,
  FaceAdapterModel,
  FaceFrameCompareResponse,
  FaceTrainerDataset,
  FaceTrainerFrame,
  FaceTrainerStatusResponse,
  Project,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useStudio } from "@/components/providers/StudioProvider";

function fmtTime(sec: number) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

const PRIORITY_LABELS: Record<string, { label: string; color: string }> = {
  uncertain: { label: "Needs Review · Low Conf", color: "text-amber-300 border-amber-400/40 bg-amber-500/10" },
  no_face_scene: { label: "0 AI Faces · Check Missed", color: "text-sky-300 border-sky-400/40 bg-sky-500/10" },
  multi_face: { label: "Group / Multi-Face", color: "text-cf-accent border-cf-accent/40 bg-cf-moss" },
  scene_cut: { label: "Scene Cut", color: "text-cf-text border-cf-border bg-cf-panel" },
  timeline: { label: "Timeline Keyframe", color: "text-cf-muted border-cf-border bg-cf-panel" },
};

export default function FaceTrainerPage() {
  const { toast } = useStudio();
  const canvasBoxRef = useRef<HTMLDivElement | null>(null);

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [maxFrames, setMaxFrames] = useState<number>(20);
  const [samplingMode, setSamplingMode] = useState<"smart_diverse" | "uniform">("smart_diverse");

  const [trainerStatus, setTrainerStatus] = useState<FaceTrainerStatusResponse | null>(null);
  const [dataset, setDataset] = useState<FaceTrainerDataset | null>(null);
  const [activeIndex, setActiveIndex] = useState<number>(0);

  // Editable draft for the active frame
  const [draftBoxes, setDraftBoxes] = useState<AnnotatedFaceBox[]>([]);
  const [draftNoFaces, setDraftNoFaces] = useState<boolean>(false);
  const [dirty, setDirty] = useState<boolean>(false);

  // Draw new box drag state (percentage 0..100 coordinates during drag)
  const [dragStart, setDragStart] = useState<{ xPct: number; yPct: number } | null>(null);
  const [dragCurr, setDragCurr] = useState<{ xPct: number; yPct: number } | null>(null);

  // Async flags
  const [loading, setLoading] = useState<boolean>(true);
  const [extracting, setExtracting] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [training, setTraining] = useState<boolean>(false);
  const [resetting, setResetting] = useState<boolean>(false);
  const [comparing, setComparing] = useState<boolean>(false);
  const [compareResult, setCompareResult] = useState<FaceFrameCompareResponse | null>(null);
  const [lastTrainedModel, setLastTrainedModel] = useState<FaceAdapterModel | null>(null);
  const [trainScopeAll, setTrainScopeAll] = useState<boolean>(true);

  const refreshStatus = useCallback(async () => {
    const st = await api.getFaceTrainerStatus().catch(() => null);
    if (st) setTrainerStatus(st);
  }, []);

  useEffect(() => {
    Promise.all([api.listProjects().catch(() => []), api.getFaceTrainerStatus().catch(() => null)])
      .then(([pList, st]) => {
        const ready = pList.filter((p) => p.status === "ready" || p.status === "completed");
        setProjects(ready);
        if (st) setTrainerStatus(st);
        const defaultProj =
          st?.datasets?.[0]?.project_id && ready.some((p) => p.id === st.datasets[0].project_id)
            ? st.datasets[0].project_id
            : ready[0]?.id || "";
        if (defaultProj) setSelectedProjectId(defaultProj);
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!selectedProjectId) {
      setDataset(null);
      return;
    }
    api
      .getFaceTrainerFrames(selectedProjectId)
      .then((ds) => {
        setDataset(ds);
        setActiveIndex(0);
        setCompareResult(null);
      })
      .catch(() => setDataset(null));
  }, [selectedProjectId]);

  const activeFrame: FaceTrainerFrame | null = useMemo(() => {
    if (!dataset || dataset.frames.length === 0) return null;
    const clamped = Math.max(0, Math.min(dataset.frames.length - 1, activeIndex));
    return dataset.frames[clamped] || null;
  }, [dataset, activeIndex]);

  useEffect(() => {
    if (!activeFrame) {
      setDraftBoxes([]);
      setDraftNoFaces(false);
      setDirty(false);
      setCompareResult(null);
      return;
    }
    setDraftBoxes(activeFrame.boxes);
    setDraftNoFaces(activeFrame.no_faces);
    setDirty(false);
    setCompareResult(null);
  }, [activeFrame?.frame_id, activeFrame?.annotated, activeFrame?.no_faces, activeFrame?.boxes.length]);

  const selectedProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId) || null,
    [projects, selectedProjectId]
  );

  const handleExtract = async () => {
    if (!selectedProjectId) return;
    setExtracting(true);
    try {
      const ds = await api.extractFaceTrainerFrames(selectedProjectId, {
        max_frames: maxFrames,
        sampling_mode: samplingMode,
        preserve_existing: true,
      });
      setDataset(ds);
      setActiveIndex(0);
      await refreshStatus();
      toast.success(
        `Extracted ${ds.frames.length} diverse keyframes from full original video (${fmtTime(ds.media_duration)})`
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to extract keyframes");
    } finally {
      setExtracting(false);
    }
  };

  const persistFrame = async (
    boxesToSave: AnnotatedFaceBox[],
    noFacesFlag: boolean,
    advanceNext = false
  ) => {
    if (!selectedProjectId || !activeFrame) return;
    setSaving(true);
    try {
      const nextDs = await api.saveFaceTrainerAnnotations(selectedProjectId, activeFrame.frame_id, {
        boxes: boxesToSave,
        no_faces: noFacesFlag,
      });
      setDataset(nextDs);
      setDirty(false);
      await refreshStatus();
      if (advanceNext && nextDs.frames.length > 0) {
        setActiveIndex((prev) => (prev + 1 < nextDs.frames.length ? prev + 1 : prev));
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save frame annotations");
    } finally {
      setSaving(false);
    }
  };

  const toggleBoxSelected = (boxId: string) => {
    setDraftNoFaces(false);
    setDraftBoxes((prev) =>
      prev.map((b) => (b.id === boxId ? { ...b, selected: !b.selected } : b))
    );
    setDirty(true);
  };

  const removeManualBox = (boxId: string) => {
    setDraftBoxes((prev) => prev.filter((b) => b.id !== boxId));
    setDirty(true);
  };

  const toRelativePct = (clientX: number, clientY: number) => {
    const el = canvasBoxRef.current;
    if (!el) return { xPct: 0, yPct: 0 };
    const rect = el.getBoundingClientRect();
    const xPct = Math.max(0, Math.min(100, ((clientX - rect.left) / Math.max(1, rect.width)) * 100));
    const yPct = Math.max(0, Math.min(100, ((clientY - rect.top) / Math.max(1, rect.height)) * 100));
    return { xPct, yPct };
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || !activeFrame) return;
    if ((e.target as HTMLElement).closest("[data-face-box]")) return;
    const pt = toRelativePct(e.clientX, e.clientY);
    setDragStart(pt);
    setDragCurr(pt);
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragStart) return;
    setDragCurr(toRelativePct(e.clientX, e.clientY));
  };

  const handlePointerUp = () => {
    if (!dragStart || !dragCurr || !activeFrame) {
      setDragStart(null);
      setDragCurr(null);
      return;
    }
    const x0Pct = Math.min(dragStart.xPct, dragCurr.xPct);
    const y0Pct = Math.min(dragStart.yPct, dragCurr.yPct);
    const wPct = Math.abs(dragCurr.xPct - dragStart.xPct);
    const hPct = Math.abs(dragCurr.yPct - dragStart.yPct);
    setDragStart(null);
    setDragCurr(null);

    if (wPct < 2.0 || hPct < 2.0) return;

    const newBox: AnnotatedFaceBox = {
      id: `manual_${Date.now().toString(36)}`,
      x: Math.max(0, Math.round((x0Pct / 100) * activeFrame.frame_width)),
      y: Math.max(0, Math.round((y0Pct / 100) * activeFrame.frame_height)),
      width: Math.max(8, Math.round((wPct / 100) * activeFrame.frame_width)),
      height: Math.max(8, Math.round((hPct / 100) * activeFrame.frame_height)),
      source: "manual",
      confidence: 1.0,
      selected: true,
    };
    setDraftNoFaces(false);
    setDraftBoxes((prev) => [...prev, newBox]);
    setDirty(true);
  };

  const handleTrain = async () => {
    if (dirty && activeFrame) {
      await persistFrame(draftBoxes, draftNoFaces, false);
    }
    setTraining(true);
    try {
      const model = await api.trainFaceTrainerModel(trainScopeAll ? null : selectedProjectId);
      setLastTrainedModel(model);
      await refreshStatus();
      if (model.metrics.promoted) {
        toast.success(model.metrics.message);
      } else {
        toast.error(model.metrics.message);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Fine-tuning failed");
    } finally {
      setTraining(false);
    }
  };

  const handleResetModel = async () => {
    setResetting(true);
    try {
      await api.resetFaceTrainerModel();
      setLastTrainedModel(null);
      setCompareResult(null);
      await refreshStatus();
      toast.info("Reset cleanly back to base YuNet face model");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not reset model");
    } finally {
      setResetting(false);
    }
  };

  const handleCompare = async () => {
    if (!selectedProjectId || !activeFrame) return;
    setComparing(true);
    try {
      const res = await api.compareFaceTrainerFrame(selectedProjectId, activeFrame.frame_id);
      setCompareResult(res);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to compare detections");
    } finally {
      setComparing(false);
    }
  };

  const handleDeleteFrame = async () => {
    if (!selectedProjectId || !activeFrame) return;
    try {
      const nextDs = await api.deleteFaceTrainerFrame(selectedProjectId, activeFrame.frame_id);
      setDataset(nextDs);
      setActiveIndex((prev) => Math.max(0, Math.min(prev, nextDs.frames.length - 1)));
      await refreshStatus();
      toast.info("Removed frame from training dataset");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not remove frame");
    }
  };

  // Keyboard navigation when viewing frames
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes((e.target as HTMLElement)?.tagName)) return;
      if (!dataset || dataset.frames.length === 0) return;
      if (e.key === "ArrowRight") {
        setActiveIndex((p) => Math.min(dataset.frames.length - 1, p + 1));
      } else if (e.key === "ArrowLeft") {
        setActiveIndex((p) => Math.max(0, p - 1));
      } else if (e.key === "Enter" && activeFrame) {
        e.preventDefault();
        persistFrame(draftBoxes, draftNoFaces, true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dataset?.frames.length, activeFrame?.frame_id, draftBoxes, draftNoFaces]);

  const activeAdapter = lastTrainedModel || trainerStatus?.adapter || null;
  const annotatedCount = useMemo(
    () =>
      (dataset?.frames || []).filter(
        (fr) => fr.annotated || fr.no_faces || fr.boxes.some((b) => b.source === "manual" || !b.selected)
      ).length,
    [dataset]
  );

  if (loading) {
    return (
      <div className="max-w-xl mx-auto py-16 text-center">
        <Loader2 className="w-6 h-6 animate-spin text-cf-accent mx-auto mb-2" />
        <p className="text-xs text-cf-muted">Loading Smart Face Trainer...</p>
      </div>
    );
  }

  return (
    <div className="space-y-6 cf-animate-enter">
      {/* Header */}
      <div className="relative overflow-hidden rounded-3xl border border-cf-border/90 bg-gradient-to-br from-cf-panel via-cf-panel to-cf-moss/40 p-6 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.65)]">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-cf-moss border border-cf-accent/35 text-[11px] font-mono font-semibold text-cf-accent uppercase tracking-wider">
              <ScanFace className="w-3 h-3" />
              Non-Degrading Face Lab · 100% Offline
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.03em] text-cf-text">
              Smart Face Detection Trainer &amp; Annotator
            </h1>
            <p className="text-sm text-cf-muted max-w-3xl">
              Extract keyframes straight from your full original video (smartly deduplicated for &gt;5 min videos so you never label hundreds of duplicates), select or draw missed faces, and safely fine-tune a residual adapter protected by a No-Degradation Validation Gate.
            </p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {trainerStatus?.adapter_active ? (
              <span className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-cf-moss border border-cf-accent/45 text-xs font-mono font-semibold text-cf-accent shadow-sm">
                <ShieldCheck className="w-4 h-4" />
                Adapter Active · {trainerStatus.adapter?.version_hash}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-cf-panel border border-cf-border text-xs font-mono text-cf-muted">
                Base YuNet + Profile Haar Active
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Extraction Bar */}
      <Card className="p-4 sm:p-5">
        <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
          <div className="md:col-span-5">
            <label className="cf-label">Original Video Project</label>
            <select
              value={selectedProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
              className="cf-select text-xs"
            >
              {projects.length === 0 && <option value="">No ready video projects yet</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({fmtTime(p.duration || 0)})
                </option>
              ))}
            </select>
          </div>

          <div className="md:col-span-2">
            <label className="cf-label">Keyframe Budget</label>
            <select
              value={maxFrames}
              onChange={(e) => setMaxFrames(Number(e.target.value))}
              className="cf-select text-xs"
            >
              <option value={12}>12 Quick Frames</option>
              <option value={20}>20 Smart Frames (Best)</option>
              <option value={30}>30 Deep Frames</option>
              <option value={48}>48 Max Frames</option>
            </select>
          </div>

          <div className="md:col-span-3">
            <label className="cf-label">Sampling Strategy (&gt;5m Anti-Hassle)</label>
            <select
              value={samplingMode}
              onChange={(e) => setSamplingMode(e.target.value as "smart_diverse" | "uniform")}
              className="cf-select text-xs"
            >
              <option value="smart_diverse">Smart Diverse · Dedup + Low-Conf Priority</option>
              <option value="uniform">Uniform Full-Video Timeline</option>
            </select>
          </div>

          <div className="md:col-span-2">
            <Button
              onClick={handleExtract}
              disabled={!selectedProjectId || extracting}
              className="w-full"
            >
              {extracting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Film className="w-4 h-4" />}
              {dataset?.frames.length ? "Re-Sample" : "Extract Frames"}
            </Button>
          </div>
        </div>
        {selectedProject && (selectedProject.duration || 0) >= 300 && (
          <p className="text-[11px] text-cf-accent mt-2.5 flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 shrink-0" />
            Long video detected ({fmtTime(selectedProject.duration || 0)}): Smart Diverse Sampling scans scene cuts &amp; visual uniqueness across the whole video and skips near-identical frames so you only label {maxFrames} high-value frames.
          </p>
        )}
      </Card>

      {/* Main 2-Column Annotation & Training Studio */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* LEFT 8 cols: Interactive Frame Annotator */}
        <div className="lg:col-span-8 space-y-4">
          {!activeFrame ? (
            <Card className="p-12 text-center border-dashed space-y-2">
              <ScanFace className="w-9 h-9 text-cf-accent mx-auto" />
              <div className="text-sm font-semibold text-cf-text">
                No extracted keyframes for this video yet
              </div>
              <p className="text-xs text-cf-muted max-w-md mx-auto">
                Click <strong>Extract Frames</strong> above to pull smart non-redundant frames directly from your original video.
              </p>
            </Card>
          ) : (
            <Card className="p-4 sm:p-5 space-y-4">
              {/* Frame Top Toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-cf-border">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-mono font-semibold text-cf-text">
                    Frame {activeIndex + 1}/{dataset?.frames.length || 0}
                  </span>
                  <span className="font-mono text-cf-accent">@ {fmtTime(activeFrame.t_sec)}</span>
                  <span
                    className={`px-2 py-0.5 rounded border text-[10px] font-mono ${
                      (PRIORITY_LABELS[activeFrame.priority_reason] || PRIORITY_LABELS.timeline).color
                    }`}
                  >
                    {(PRIORITY_LABELS[activeFrame.priority_reason] || PRIORITY_LABELS.timeline).label}
                  </span>
                  {activeFrame.annotated && (
                    <span className="inline-flex items-center gap-1 text-[10px] font-mono text-cf-accent">
                      <CheckCircle2 className="w-3 h-3" /> Labeled
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setActiveIndex((p) => Math.max(0, p - 1))}
                    disabled={activeIndex <= 0}
                    title="Previous frame (Left Arrow)"
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      setActiveIndex((p) =>
                        dataset ? Math.min(dataset.frames.length - 1, p + 1) : p
                      )
                    }
                    disabled={!dataset || activeIndex >= dataset.frames.length - 1}
                    title="Next frame (Right Arrow)"
                  >
                    <ChevronRight className="w-3.5 h-3.5" />
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={handleCompare}
                    disabled={comparing}
                    title="Compare Base YuNet vs Fine-Tuned Adapter live on this frame"
                  >
                    {comparing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Eye className="w-3.5 h-3.5" />}
                    Test Model
                  </Button>
                </div>
              </div>

              {/* Annotation Instruction Banner */}
              <div className="text-[11px] text-cf-muted bg-cf-deep/90 border border-cf-border rounded-xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2">
                <span>
                  <strong className="text-cf-accent">Click</strong> any box to toggle Keep / Ignore ·{" "}
                  <strong className="text-cf-accent">Drag</strong> on empty frame area to draw a box around any missed face · Press{" "}
                  <kbd className="px-1 py-0.5 rounded bg-cf-panel border border-cf-border text-[10px]">Enter</kbd> to Save &amp; Next.
                </span>
                <span className="font-mono text-cf-text">
                  {draftNoFaces
                    ? "Marked: No Faces"
                    : `${draftBoxes.filter((b) => b.selected).length} main face(s)`}
                </span>
              </div>

              {/* Interactive Annotation Canvas */}
              <div className="relative bg-black rounded-2xl overflow-hidden border border-cf-border select-none shadow-inner">
                <div
                  ref={canvasBoxRef}
                  onPointerDown={handlePointerDown}
                  onPointerMove={handlePointerMove}
                  onPointerUp={handlePointerUp}
                  className="relative w-full cursor-crosshair touch-none"
                >
                  <img
                    src={api.getFaceTrainerFrameImageUrl(selectedProjectId, activeFrame.frame_id)}
                    alt={`Training frame at ${activeFrame.t_sec}s`}
                    draggable={false}
                    className="w-full h-auto block pointer-events-none"
                  />

                  {/* Active Drag Rectangle */}
                  {dragStart && dragCurr && (
                    <div
                      style={{
                        left: `${Math.min(dragStart.xPct, dragCurr.xPct)}%`,
                        top: `${Math.min(dragStart.yPct, dragCurr.yPct)}%`,
                        width: `${Math.abs(dragCurr.xPct - dragStart.xPct)}%`,
                        height: `${Math.abs(dragCurr.yPct - dragStart.yPct)}%`,
                      }}
                      className="absolute border-2 border-dashed border-cf-accent bg-cf-accent/20 pointer-events-none"
                    />
                  )}

                  {/* Compare Overlay Mode OR Editable Annotation Boxes */}
                  {compareResult
                    ? (
                      <>
                        {compareResult.base_boxes.map((b, i) => (
                          <div
                            key={`b_${i}`}
                            style={{
                              left: `${(b.x / activeFrame.frame_width) * 100}%`,
                              top: `${(b.y / activeFrame.frame_height) * 100}%`,
                              width: `${(b.width / activeFrame.frame_width) * 100}%`,
                              height: `${(b.height / activeFrame.frame_height) * 100}%`,
                            }}
                            className="absolute border-2 border-dashed border-sky-400 pointer-events-none"
                          >
                            <span className="absolute -top-5 left-0 px-1 py-0.5 text-[9px] font-mono bg-sky-900/90 text-sky-200 rounded whitespace-nowrap">
                              Base {Math.round(b.confidence * 100)}%
                            </span>
                          </div>
                        ))}
                        {compareResult.tuned_boxes.map((b, i) => (
                          <div
                            key={`t_${i}`}
                            style={{
                              left: `${(b.x / activeFrame.frame_width) * 100}%`,
                              top: `${(b.y / activeFrame.frame_height) * 100}%`,
                              width: `${(b.width / activeFrame.frame_width) * 100}%`,
                              height: `${(b.height / activeFrame.frame_height) * 100}%`,
                            }}
                            className="absolute border-2 border-emerald-400 bg-emerald-400/10 pointer-events-none"
                          >
                            <span className="absolute -bottom-5 left-0 px-1 py-0.5 text-[9px] font-mono bg-emerald-950/95 text-emerald-300 rounded whitespace-nowrap">
                              Tuned {Math.round(b.confidence * 100)}% ({b.source})
                            </span>
                          </div>
                        ))}
                      </>
                    )
                    : !draftNoFaces &&
                      draftBoxes.map((b) => {
                        const left = (b.x / activeFrame.frame_width) * 100;
                        const top = (b.y / activeFrame.frame_height) * 100;
                        const width = (b.width / activeFrame.frame_width) * 100;
                        const height = (b.height / activeFrame.frame_height) * 100;
                        return (
                          <div
                            key={b.id}
                            data-face-box="true"
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleBoxSelected(b.id);
                            }}
                            style={{
                              left: `${left}%`,
                              top: `${top}%`,
                              width: `${width}%`,
                              height: `${height}%`,
                            }}
                            className={`absolute border-2 cursor-pointer transition-colors ${
                              b.selected
                                ? b.source === "manual"
                                  ? "border-cf-accent bg-cf-accent/15 shadow-[0_0_0_1px_rgba(0,0,0,0.6)]"
                                  : "border-emerald-400 bg-emerald-400/10 shadow-[0_0_0_1px_rgba(0,0,0,0.6)]"
                                : "border-rose-400/80 border-dashed bg-rose-500/10 opacity-70"
                            }`}
                            title="Click to toggle Main Face vs Ignored"
                          >
                            <span
                              className={`absolute -top-5 left-0 px-1.5 py-0.5 rounded text-[9px] font-mono font-semibold whitespace-nowrap ${
                                b.selected
                                  ? "bg-black/85 text-emerald-300 border border-emerald-400/40"
                                  : "bg-black/85 text-rose-300 border border-rose-400/40"
                              }`}
                            >
                              {b.selected
                                ? b.source === "manual"
                                  ? "Manual Face ✓"
                                  : `AI Face ${Math.round(b.confidence * 100)}% ✓`
                                : "Ignored ✕"}
                            </span>
                            {b.source === "manual" && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  removeManualBox(b.id);
                                }}
                                className="absolute -top-2 -right-2 w-4 h-4 rounded-full bg-rose-600 text-white text-[10px] leading-none flex items-center justify-center shadow"
                                title="Delete manual box"
                              >
                                ×
                              </button>
                            )}
                          </div>
                        );
                      })}
                </div>
              </div>

              {compareResult && (
                <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border text-xs flex flex-wrap items-center justify-between gap-2">
                  <span>
                    <strong className="text-sky-300">Base:</strong> {compareResult.base_boxes.length} face(s) ·{" "}
                    <strong className="text-emerald-300">Fine-Tuned:</strong> {compareResult.tuned_boxes.length} face(s)
                  </span>
                  <button
                    type="button"
                    onClick={() => setCompareResult(null)}
                    className="text-cf-accent hover:underline text-[11px]"
                  >
                    Back to Edit Annotations
                  </button>
                </div>
              )}

              {/* Frame Actions */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setDraftNoFaces(true);
                      setDirty(true);
                      persistFrame(draftBoxes, true, true);
                    }}
                    disabled={saving}
                  >
                    <Ban className="w-3.5 h-3.5" />
                    No Faces Here
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setDraftNoFaces(false);
                      setDraftBoxes((prev) => prev.map((b) => ({ ...b, selected: true })));
                      setDirty(true);
                    }}
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Approve All Boxes
                  </Button>
                  <Button size="sm" variant="ghost" onClick={handleDeleteFrame} title="Delete frame from dataset">
                    <Trash2 className="w-3.5 h-3.5 text-cf-dim" />
                  </Button>
                </div>

                <Button
                  size="sm"
                  onClick={() => persistFrame(draftBoxes, draftNoFaces, true)}
                  disabled={saving}
                >
                  {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
                  {dirty ? "Save Labels & Next Frame" : "Confirm & Next Frame"}
                </Button>
              </div>

              {/* Scrollable Keyframe Strip */}
              {dataset && dataset.frames.length > 0 && (
                <div className="pt-2 border-t border-cf-border">
                  <div className="flex gap-2 overflow-x-auto pb-1.5">
                    {dataset.frames.map((fr, idx) => {
                      const isCurr = idx === activeIndex;
                      const posCnt = fr.no_faces ? 0 : fr.boxes.filter((b) => b.selected).length;
                      return (
                        <button
                          key={fr.frame_id}
                          type="button"
                          onClick={() => setActiveIndex(idx)}
                          className={`relative shrink-0 w-24 rounded-xl overflow-hidden border text-left transition-all ${
                            isCurr
                              ? "border-cf-accent ring-2 ring-cf-accent/50 shadow-md"
                              : fr.annotated
                              ? "border-emerald-500/50 opacity-90"
                              : "border-cf-border opacity-75 hover:opacity-100"
                          }`}
                        >
                          <img
                            src={api.getFaceTrainerFrameImageUrl(selectedProjectId, fr.frame_id)}
                            alt={`Frame ${idx + 1}`}
                            className="w-full h-14 object-cover"
                          />
                          <div className="px-1.5 py-0.5 bg-cf-panel flex items-center justify-between text-[9px] font-mono">
                            <span className="text-cf-text">{fmtTime(fr.t_sec)}</span>
                            <span className={fr.annotated ? "text-emerald-400" : "text-cf-dim"}>
                              {fr.no_faces ? "0" : `${posCnt}f`} {fr.annotated ? "✓" : ""}
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </Card>
          )}
        </div>

        {/* RIGHT 4 cols: Safe Fine-Tuning Engine & No-Degradation Validation Metrics */}
        <div className="lg:col-span-4 space-y-5 lg:sticky lg:top-20">
          <Card className="p-4 sm:p-5 space-y-4">
            <div className="flex items-center gap-2 pb-3 border-b border-cf-border">
              <Layers className="w-4 h-4 text-cf-accent" />
              <h2 className="text-base font-bold text-cf-text">Non-Degrading Model Training</h2>
            </div>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border">
                <div className="text-[10px] font-mono uppercase text-cf-dim">This Video Labeled</div>
                <div className="text-base font-bold font-mono text-cf-text mt-0.5">
                  {annotatedCount} / {dataset?.frames.length || 0}
                </div>
              </div>
              <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border">
                <div className="text-[10px] font-mono uppercase text-cf-dim">All-Video Faces</div>
                <div className="text-base font-bold font-mono text-cf-accent mt-0.5">
                  {trainerStatus?.total_positive_boxes || 0} pos
                </div>
              </div>
            </div>

            <label className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-cf-deep border border-cf-border text-xs cursor-pointer text-cf-text">
              <span>Combine labels across all annotated videos</span>
              <input
                type="checkbox"
                checked={trainScopeAll}
                onChange={(e) => setTrainScopeAll(e.target.checked)}
                className="cf-checkbox"
              />
            </label>

            <div className="text-[11px] text-cf-muted space-y-1.5 leading-relaxed">
              <p>
                <strong className="text-cf-text">How Non-Degrading Fine-Tuning Works:</strong>
              </p>
              <ul className="list-disc pl-4 space-y-1">
                <li>Base YuNet high-confidence neural weights stay untouched (zero catastrophic forgetting).</li>
                <li>Trains a regularized residual HOG/HSV/symmetry head + face prototype bank on your selected &amp; drawn boxes.</li>
                <li>Holdout <strong>Safety Gate</strong> blocks promotion automatically if tuned F1 or recall ever drops below base.</li>
              </ul>
            </div>

            <div className="space-y-2 pt-1">
              <Button
                size="lg"
                onClick={handleTrain}
                disabled={training || (trainerStatus?.annotated_frames || 0) + (dirty ? 1 : 0) < 2}
                className="w-full"
              >
                {training ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
                Fine-Tune Face Model Safely
              </Button>

              {trainerStatus?.adapter_active && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={handleResetModel}
                  disabled={resetting}
                  className="w-full"
                >
                  {resetting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                  Reset to Unmodified Base Model
                </Button>
              )}
            </div>

            {activeAdapter && (
              <div
                className={`p-3 rounded-lg border space-y-2 text-xs ${
                  activeAdapter.metrics.safety_gate_passed
                    ? "bg-cf-moss/55 border-cf-accent/40"
                    : "bg-amber-950/30 border-amber-500/40"
                }`}
              >
                <div className="flex items-center justify-between gap-2 font-semibold">
                  <span className="flex items-center gap-1.5 text-cf-text">
                    {activeAdapter.metrics.safety_gate_passed ? (
                      <ShieldCheck className="w-4 h-4 text-cf-accent" />
                    ) : (
                      <AlertTriangle className="w-4 h-4 text-amber-400" />
                    )}
                    {activeAdapter.metrics.promoted ? "Safety Gate PASSED" : "Safety Gate Guarded"}
                  </span>
                  <span className="font-mono text-[10px] text-cf-dim">
                    val={activeAdapter.metrics.val_frames}f
                  </span>
                </div>

                <p className="text-[11px] text-cf-muted">{activeAdapter.metrics.message}</p>

                <div className="grid grid-cols-2 gap-2 pt-1 font-mono text-[11px]">
                  <div className="p-2 rounded bg-cf-bg/70 border border-cf-border">
                    <div className="text-[9px] text-cf-dim uppercase">Base F1 / Recall</div>
                    <div className="text-cf-text font-semibold">
                      {(activeAdapter.metrics.base_f1 * 100).toFixed(0)}% / {(activeAdapter.metrics.base_recall * 100).toFixed(0)}%
                    </div>
                  </div>
                  <div className="p-2 rounded bg-cf-bg/70 border border-cf-border">
                    <div className="text-[9px] text-cf-dim uppercase">Tuned F1 / Recall</div>
                    <div className="text-cf-accent font-semibold">
                      {(activeAdapter.metrics.tuned_f1 * 100).toFixed(0)}% / {(activeAdapter.metrics.tuned_recall * 100).toFixed(0)}%
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between text-[10px] font-mono text-cf-dim pt-1">
                  <span>Rescued missed: +{activeAdapter.metrics.rescued_missed_faces}</span>
                  <span>Rejected false pos: -{activeAdapter.metrics.suppressed_false_positives}</span>
                </div>
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
