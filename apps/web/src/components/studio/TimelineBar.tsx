"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import {
  CandidateClip,
  CharacterFocusPlan,
  SceneBoundary,
  TimelineCharacterRule,
} from "@/types";
import {
  Crosshair,
  Film,
  Plus,
  Scissors,
  Trash2,
  Users,
  X,
} from "lucide-react";

interface TimelineBarProps {
  projectId?: string;
  duration: number;
  currentTime: number;
  clips: CandidateClip[];
  scenes: SceneBoundary[];
  activeClipId?: string | null;
  focusPlan?: CharacterFocusPlan;
  activeCharId?: string | null;
  selectedRuleId?: string | null;
  pickFaceMode?: boolean;
  onSelectChar?: (charId: string | null) => void;
  onDeleteChar?: (charId: string) => void;
  onSelectRuleId?: (ruleId: string | null) => void;
  onTogglePickMode?: () => void;
  onUpdateRules?: (rules: TimelineCharacterRule[]) => void;
  onSeek: (time: number, keepPaused?: boolean) => void;
  onSelectClip?: (clip: CandidateClip) => void;
}

const CLIP_COLORS = [
  "bg-cf-accent/30 border-cf-accent/80 text-cf-text",
  "bg-emerald-500/30 border-emerald-400/75 text-cf-text",
  "bg-teal-500/30 border-teal-400/75 text-cf-text",
  "bg-lime-500/25 border-lime-400/75 text-cf-text",
  "bg-cf-raised border-cf-accent/65 text-cf-accent",
];

const CHAR_RULE_COLORS = [
  "bg-emerald-500/80 border-emerald-300 text-cf-accent-ink",
  "bg-sky-500/80 border-sky-300 text-cf-accent-ink",
  "bg-amber-400/85 border-amber-200 text-cf-accent-ink",
  "bg-violet-500/80 border-violet-300 text-white",
  "bg-rose-500/80 border-rose-300 text-white",
];

function fmtTime(s: number) {
  const secVal = Math.max(0, s);
  const m = Math.floor(secVal / 60);
  const sec = Math.floor(secVal % 60);
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

type DragOp =
  | { type: "scrub-main" }
  | { type: "resize-start"; ruleId: string }
  | { type: "resize-end"; ruleId: string }
  | { type: "move-rule"; ruleId: string; anchorOffset: number; spanLen: number }
  | { type: "create"; anchorT: number; currentT: number };

export const TimelineBar: React.FC<TimelineBarProps> = ({
  projectId,
  duration,
  currentTime,
  clips,
  scenes,
  activeClipId,
  focusPlan,
  activeCharId,
  selectedRuleId: controlledSelectedRuleId,
  pickFaceMode = false,
  onSelectChar,
  onDeleteChar,
  onSelectRuleId,
  onTogglePickMode,
  onUpdateRules,
  onSeek,
  onSelectClip,
}) => {
  const total = Math.max(1, duration || 1);
  const mainTrackRef = useRef<HTMLDivElement | null>(null);
  const charTrackRef = useRef<HTMLDivElement | null>(null);

  const characters = focusPlan?.characters || [];
  const rules = focusPlan?.timeline_rules || [];

  const [draftRules, setDraftRules] = useState<TimelineCharacterRule[] | null>(null);
  const [uncontrolledRuleId, setUncontrolledRuleId] = useState<string | null>(null);
  const selectedRuleId =
    controlledSelectedRuleId !== undefined ? controlledSelectedRuleId : uncontrolledRuleId;
  const setSelectedRuleId = (id: string | null) => {
    setUncontrolledRuleId(id);
    onSelectRuleId?.(id);
  };

  const [dragOp, setDragOp] = useState<DragOp | null>(null);
  const [markStart, setMarkStart] = useState<number>(0);
  const [markEnd, setMarkEnd] = useState<number>(() => Math.min(total, 15));

  const displayedRules = draftRules ?? rules;

  const charMap = useMemo(() => {
    const map: Record<string, { name: string; color: string }> = {};
    characters.forEach((ch, idx) => {
      map[ch.id] = {
        name: ch.name,
        color: CHAR_RULE_COLORS[idx % CHAR_RULE_COLORS.length],
      };
    });
    return map;
  }, [characters]);

  const activeChar = characters.find((c) => c.id === activeCharId) || null;
  const selectedRule = displayedRules.find((r) => r.id === selectedRuleId) || null;

  const elementXToTime = (el: HTMLDivElement | null, clientX: number): number => {
    if (!el) return currentTime;
    const rect = el.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
    return Math.round(ratio * total * 20) / 20; // crisp 0.05s snap
  };

  useEffect(() => {
    if (!dragOp) return;

    const handleMove = (ev: PointerEvent) => {
      if (dragOp.type === "scrub-main") {
        const t = elementXToTime(mainTrackRef.current, ev.clientX);
        onSeek(t, true);
        return;
      }
      const t = elementXToTime(charTrackRef.current, ev.clientX);
      if (dragOp.type === "resize-start" || dragOp.type === "resize-end") {
        setDraftRules((prev) => {
          const base = prev ?? rules;
          return base.map((r) => {
            if (r.id !== dragOp.ruleId) return r;
            if (dragOp.type === "resize-start") {
              const clamped = Math.max(0, Math.min(r.end - 0.5, t));
              onSeek(clamped, true);
              return { ...r, start: clamped };
            }
            const clamped = Math.min(total, Math.max(r.start + 0.5, t));
            onSeek(clamped, true);
            return { ...r, end: clamped };
          });
        });
      } else if (dragOp.type === "move-rule") {
        setDraftRules((prev) => {
          const base = prev ?? rules;
          return base.map((r) => {
            if (r.id !== dragOp.ruleId) return r;
            const nextStart = Math.max(0, Math.min(total - dragOp.spanLen, t - dragOp.anchorOffset));
            const roundedStart = Math.round(nextStart * 20) / 20;
            const roundedEnd = Math.round((roundedStart + dragOp.spanLen) * 20) / 20;
            onSeek(roundedStart, true);
            return { ...r, start: roundedStart, end: roundedEnd };
          });
        });
      } else if (dragOp.type === "create") {
        onSeek(t, true);
        setDragOp((prev) => (prev && prev.type === "create" ? { ...prev, currentT: t } : prev));
      }
    };

    const handleUp = () => {
      if (
        dragOp.type === "resize-start" ||
        dragOp.type === "resize-end" ||
        dragOp.type === "move-rule"
      ) {
        setDraftRules((prev) => {
          if (prev && onUpdateRules) {
            onUpdateRules([...prev].sort((a, b) => a.start - b.start));
          }
          return null;
        });
      } else if (dragOp.type === "create") {
        const s = Math.min(dragOp.anchorT, dragOp.currentT);
        const e = Math.max(dragOp.anchorT, dragOp.currentT);
        if (e - s >= 0.5 && activeCharId && onUpdateRules) {
          const newRule: TimelineCharacterRule = {
            id: `rule_${Date.now()}`,
            start: Math.round(s * 100) / 100,
            end: Math.round(e * 100) / 100,
            character_id: activeCharId,
            mode: "focus_character",
            stability_mode: "steady_lock",
          };
          setSelectedRuleId(newRule.id);
          onUpdateRules([...rules, newRule].sort((a, b) => a.start - b.start));
        }
      }
      setDragOp(null);
    };

    window.addEventListener("pointermove", handleMove);
    window.addEventListener("pointerup", handleUp);
    return () => {
      window.removeEventListener("pointermove", handleMove);
      window.removeEventListener("pointerup", handleUp);
    };
  }, [dragOp, rules, activeCharId, total, onSeek, onUpdateRules]);

  const handleAddSceneOrMarkedRule = (useCurrentScene: boolean) => {
    if (!activeCharId || !onUpdateRules) return;
    let rStart = markStart;
    let rEnd = markEnd;
    if (useCurrentScene) {
      const hitScene = scenes.find((sc) => currentTime >= sc.start && currentTime <= sc.end);
      if (hitScene && hitScene.end - hitScene.start >= 0.5) {
        rStart = hitScene.start;
        rEnd = hitScene.end;
      } else {
        rStart = Math.max(0, Math.round(currentTime * 10) / 10);
        rEnd = Math.min(total, Math.round((rStart + 15) * 10) / 10);
      }
    } else if (rEnd <= rStart + 0.4) {
      rStart = Math.max(0, Math.round(currentTime * 10) / 10);
      rEnd = Math.min(total, Math.round((rStart + 15) * 10) / 10);
    }
    const newRule: TimelineCharacterRule = {
      id: `rule_${Date.now()}`,
      start: Math.round(rStart * 100) / 100,
      end: Math.round(rEnd * 100) / 100,
      character_id: activeCharId,
      mode: "focus_character",
      stability_mode: "steady_lock",
    };
    setSelectedRuleId(newRule.id);
    onUpdateRules([...rules, newRule].sort((a, b) => a.start - b.start));
  };

  const playheadPct = Math.max(0, Math.min(100, (currentTime / total) * 100));

  return (
    <div className="rounded-lg border border-cf-border bg-cf-deep p-3 space-y-2.5 select-none">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-cf-muted">
        <span className="flex items-center gap-1.5 font-semibold text-cf-text">
          <Scissors className="w-3.5 h-3.5 text-cf-accent" />
          Interactive Studio Timeline
        </span>
        <div className="flex items-center gap-3 font-mono tabular-nums">
          {scenes.length > 0 && (
            <span className="flex items-center gap-1 text-[10px] text-cf-dim">
              <Film className="w-3 h-3" />
              {scenes.length} scenes
            </span>
          )}
          <span className="text-cf-accent font-semibold">
            {fmtTime(currentTime)} / {fmtTime(total)}
          </span>
        </div>
      </div>

      {/* Main Draggable Scrub Track */}
      <div className="space-y-1.5">
        <div
          ref={mainTrackRef}
          onPointerDown={(e) => {
            const t = elementXToTime(mainTrackRef.current, e.clientX);
            setDragOp({ type: "scrub-main" });
            onSeek(t, true);
          }}
          className="relative h-11 rounded-md bg-cf-bg border border-cf-border cursor-ew-resize overflow-hidden"
          title="Click or drag smoothly across to seek the video"
        >
          {/* Scene Cut Markers */}
          {scenes.map((scene, i) => {
            if (i === 0) return null;
            const leftPct = (scene.start / total) * 100;
            return (
              <div
                key={`sc-${i}`}
                style={{ left: `${leftPct}%` }}
                title={`Scene cut at ${fmtTime(scene.start)}`}
                className="absolute top-0 bottom-0 w-px bg-cf-dim/45 pointer-events-none"
              />
            );
          })}

          {/* Discovered Clip Blocks */}
          {clips.map((clip, idx) => {
            const left = (clip.start / total) * 100;
            const width = Math.max(1.2, ((clip.end - clip.start) / total) * 100);
            const color = CLIP_COLORS[idx % CLIP_COLORS.length];
            const isSelected = activeClipId === clip.id;
            return (
              <button
                key={clip.id}
                type="button"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onSeek(clip.start, true);
                  onSelectClip?.(clip);
                }}
                style={{ left: `${left}%`, width: `${width}%` }}
                title={`#${idx + 1} (${clip.duration}s): ${clip.text?.slice(0, 80) || ""}`}
                className={`absolute top-1.5 bottom-1.5 rounded border text-[10px] font-mono font-bold flex items-center justify-center truncate px-1 transition-all ${color} ${
                  isSelected
                    ? "ring-2 ring-cf-accent shadow-sm z-10"
                    : "hover:brightness-110"
                }`}
              >
                #{idx + 1}
              </button>
            );
          })}

          {/* Draggable Playhead Needle + Thumb */}
          <div
            style={{ left: `${playheadPct}%` }}
            className="absolute top-0 bottom-0 w-0.5 bg-cf-error shadow-[0_0_8px_rgba(246,140,122,0.85)] z-20 pointer-events-none"
          >
            <div className="w-3 h-3 -ml-[5px] -mt-0.5 rounded-full bg-cf-error border border-white/80 shadow" />
          </div>
        </div>

        {/* Dedicated Smooth Slide-Seek Range Slider */}
        <div className="flex items-center gap-2 px-0.5">
          <span className="text-[10px] font-mono text-cf-dim shrink-0">Slide Seek</span>
          <input
            type="range"
            min={0}
            max={total}
            step={0.05}
            value={Math.min(total, Math.max(0, currentTime))}
            onChange={(e) => onSeek(Number(e.target.value), true)}
            aria-label="Smooth slide seek across main video"
            className="w-full h-1.5 accent-[#C1FB79] cursor-pointer"
          />
          <span className="text-[10px] font-mono tabular-nums text-cf-accent shrink-0 w-10 text-right">
            {fmtTime(currentTime)}
          </span>
        </div>
      </div>

      {/* Multi-Timeline Character Focus Lane */}
      {onUpdateRules && (
        <div className="space-y-2 pt-2 border-t border-cf-border/70">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-mono uppercase tracking-wider text-cf-muted flex items-center gap-1">
                <Users className="w-3 h-3 text-cf-accent" />
                Character Timelines:
              </span>
              {characters.map((ch) => {
                const isActive = activeCharId === ch.id;
                return (
                  <div
                    key={ch.id}
                    className={`inline-flex items-center gap-1 pl-1 pr-1.5 py-0.5 rounded-full text-[11px] font-medium border transition-colors ${
                      isActive
                        ? "bg-cf-accent text-cf-accent-ink border-cf-accent font-semibold"
                        : "bg-cf-panel text-cf-text border-cf-border hover:border-cf-accent/55"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => onSelectChar?.(isActive ? null : ch.id)}
                      className="inline-flex items-center gap-1.5 cursor-pointer pr-0.5"
                    >
                      {projectId && (
                        <img
                          src={api.getCharacterThumbnailUrl(projectId, ch.id)}
                          alt={ch.name}
                          className="w-4 h-4 rounded-full object-cover bg-black"
                          onError={(e) => {
                            (e.currentTarget as HTMLImageElement).style.display = "none";
                          }}
                        />
                      )}
                      <span>{ch.name}</span>
                    </button>
                    {onDeleteChar && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteChar(ch.id);
                        }}
                        aria-label={`Delete ${ch.name}`}
                        title={`Remove ${ch.name} and its timeline rules`}
                        className={`p-0.5 rounded-full cursor-pointer transition-colors ${
                          isActive
                            ? "hover:bg-black/20 text-cf-accent-ink"
                            : "hover:bg-cf-error/20 text-cf-muted hover:text-cf-error"
                        }`}
                      >
                        <X className="w-3 h-3" />
                      </button>
                    )}
                  </div>
                );
              })}
              {onTogglePickMode && (
                <button
                  type="button"
                  onClick={onTogglePickMode}
                  className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border transition-colors cursor-pointer ${
                    pickFaceMode
                      ? "bg-cf-accent text-cf-accent-ink border-cf-accent"
                      : "bg-cf-moss/60 text-cf-accent border-cf-accent/45 hover:bg-cf-moss"
                  }`}
                >
                  <Crosshair className="w-3 h-3" />
                  {pickFaceMode ? "Picking Face on Video..." : "+ Pick Face from Video"}
                </button>
              )}
            </div>

            {activeChar && (
              <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
                <button
                  type="button"
                  onClick={() => setMarkStart(Math.round(currentTime * 10) / 10)}
                  className="px-2 py-0.5 rounded bg-cf-panel border border-cf-border hover:border-cf-accent text-cf-text cursor-pointer"
                  title="Set In-Point to Playhead"
                >
                  In: {fmtTime(markStart)}
                </button>
                <button
                  type="button"
                  onClick={() => setMarkEnd(Math.round(currentTime * 10) / 10)}
                  className="px-2 py-0.5 rounded bg-cf-panel border border-cf-border hover:border-cf-accent text-cf-text cursor-pointer"
                  title="Set Out-Point to Playhead"
                >
                  Out: {fmtTime(markEnd)}
                </button>
                <button
                  type="button"
                  onClick={() => handleAddSceneOrMarkedRule(false)}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cf-accent text-cf-accent-ink font-semibold cursor-pointer"
                  title={`Add ${activeChar.name} for marked In/Out range`}
                >
                  <Plus className="w-3 h-3" />
                  Add Range
                </button>
                <button
                  type="button"
                  onClick={() => handleAddSceneOrMarkedRule(true)}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cf-moss text-cf-accent border border-cf-accent/45 font-semibold cursor-pointer"
                  title={`Assign ${activeChar.name} to the current scene at playhead`}
                >
                  Assign Scene
                </button>
              </div>
            )}
          </div>

          {/* Draggable Multi-Timeline Bar */}
          <div
            ref={charTrackRef}
            onPointerDown={(e) => {
              const t = elementXToTime(charTrackRef.current, e.clientX);
              if (activeCharId) {
                setDragOp({ type: "create", anchorT: t, currentT: t });
                onSeek(t, true);
              } else {
                onSeek(t, true);
              }
            }}
            title={
              activeChar
                ? `Drag across track to set a timeline duration for "${activeChar.name}", or drag pill edges to adjust`
                : "Click Pick Face on Video -> click a face -> slide pill edges here (empty sections use AI auto-clipping)"
            }
            className={`relative h-10 rounded-md bg-cf-bg border border-cf-border overflow-hidden ${
              activeCharId ? "cursor-crosshair" : "cursor-pointer"
            }`}
          >
            {/* Scene cut ticks */}
            {scenes.map((scene, i) =>
              i === 0 ? null : (
                <div
                  key={`cr-sc-${i}`}
                  style={{ left: `${(scene.start / total) * 100}%` }}
                  className="absolute top-0 bottom-0 w-px bg-cf-dim/30 pointer-events-none"
                />
              )
            )}

            {/* Background AI Auto-Clipping Hint */}
            {dragOp?.type !== "create" && (
              <div className="absolute inset-0 flex items-center justify-center text-[10px] font-mono text-cf-dim/80 pointer-events-none px-2 truncate">
                {displayedRules.length === 0
                  ? activeChar
                    ? `Drag here to add a timeline for "${activeChar.name}" · Empty areas use AI Auto-Clipping`
                    : "Click a face on the video to create a focus range · Empty timeline areas use AI Auto-Clipping"
                  : "Empty timeline areas use AI Auto-Clipping automatically"}
              </div>
            )}

            {/* Existing Character Focus Rules */}
            {displayedRules.map((rule, rIdx) => {
              const leftPct = Math.max(0, Math.min(100, (rule.start / total) * 100));
              const widthPct = Math.max(
                2.2,
                Math.min(100 - leftPct, ((rule.end - rule.start) / total) * 100)
              );
              const meta = rule.character_id ? charMap[rule.character_id] : undefined;
              const colorClass =
                meta?.color || CHAR_RULE_COLORS[rIdx % CHAR_RULE_COLORS.length];
              const label =
                rule.mode === "focus_character"
                  ? meta?.name || rule.character_id || "Person"
                  : rule.mode === "group_all"
                  ? "Group All"
                  : "Center";
              const isSel = selectedRuleId === rule.id;

              return (
                <div
                  key={rule.id}
                  onPointerDown={(e) => {
                    e.stopPropagation();
                    setSelectedRuleId(rule.id);
                    const t = elementXToTime(charTrackRef.current, e.clientX);
                    setDragOp({
                      type: "move-rule",
                      ruleId: rule.id,
                      anchorOffset: Math.max(0, t - rule.start),
                      spanLen: Math.max(0.5, rule.end - rule.start),
                    });
                    onSeek(rule.start, true);
                  }}
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  className={`absolute top-1 bottom-1 rounded border flex items-center justify-between overflow-hidden cursor-grab active:cursor-grabbing ${colorClass} ${
                    isSel ? "ring-2 ring-white z-10 shadow-md" : "opacity-90 hover:opacity-100"
                  }`}
                >
                  {/* Left Trim Handle */}
                  <div
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      setSelectedRuleId(rule.id);
                      setDragOp({ type: "resize-start", ruleId: rule.id });
                    }}
                    title="Slide left handle to adjust start time"
                    className="w-3 h-full bg-black/35 hover:bg-black/65 cursor-ew-resize shrink-0 flex items-center justify-center"
                  >
                    <div className="w-0.5 h-3.5 bg-white/90 rounded-full" />
                  </div>

                  <span className="px-1.5 text-[10px] font-bold truncate pointer-events-none">
                    {label} · {fmtTime(rule.start)}–{fmtTime(rule.end)}
                  </span>

                  {/* Right Trim Handle */}
                  <div
                    onPointerDown={(e) => {
                      e.stopPropagation();
                      setSelectedRuleId(rule.id);
                      setDragOp({ type: "resize-end", ruleId: rule.id });
                    }}
                    title="Slide right handle to adjust end time"
                    className="w-3 h-full bg-black/35 hover:bg-black/65 cursor-ew-resize shrink-0 flex items-center justify-center"
                  >
                    <div className="w-0.5 h-3.5 bg-white/90 rounded-full" />
                  </div>
                </div>
              );
            })}

            {/* Live Drag-Create Ghost Span */}
            {dragOp?.type === "create" && (() => {
              const s = Math.min(dragOp.anchorT, dragOp.currentT);
              const e = Math.max(dragOp.anchorT, dragOp.currentT);
              const leftPct = (s / total) * 100;
              const widthPct = Math.max(0.5, ((e - s) / total) * 100);
              return (
                <div
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  className="absolute top-1 bottom-1 rounded border-2 border-dashed border-cf-accent bg-cf-accent/30 pointer-events-none flex items-center justify-center text-[10px] font-mono font-bold text-white"
                >
                  {fmtTime(s)}–{fmtTime(e)}
                </div>
              );
            })()}

            {/* Playhead Needle */}
            <div
              style={{ left: `${playheadPct}%` }}
              className="absolute top-0 bottom-0 w-0.5 bg-cf-error z-20 pointer-events-none"
            />
          </div>

          {/* Inline Editor for Selected Rule on Timeline */}
          {selectedRule && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-cf-panel border border-cf-border px-2.5 py-1.5 text-[11px]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-cf-accent font-semibold">
                  {fmtTime(selectedRule.start)} → {fmtTime(selectedRule.end)}
                </span>
                {characters.length > 0 && (
                  <select
                    value={selectedRule.character_id || ""}
                    onChange={(e) =>
                      onUpdateRules(
                        rules.map((r) =>
                          r.id === selectedRule.id
                            ? { ...r, mode: "focus_character", character_id: e.target.value }
                            : r
                        )
                      )
                    }
                    className="cf-select py-0.5 px-1.5 text-[11px]"
                  >
                    {characters.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                )}
                <select
                  value={selectedRule.stability_mode}
                  onChange={(e) =>
                    onUpdateRules(
                      rules.map((r) =>
                        r.id === selectedRule.id
                          ? { ...r, stability_mode: e.target.value as "steady_lock" | "smooth_follow" }
                          : r
                      )
                    )
                  }
                  className="cf-select py-0.5 px-1.5 text-[11px]"
                >
                  <option value="steady_lock">Steady Lock</option>
                  <option value="smooth_follow">Smooth Follow</option>
                </select>
              </div>
              <button
                type="button"
                onClick={() => {
                  onUpdateRules(rules.filter((r) => r.id !== selectedRule.id));
                  setSelectedRuleId(null);
                }}
                className="inline-flex items-center gap-1 text-cf-muted hover:text-cf-error cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Remove
              </button>
            </div>
          )}
        </div>
      )}

      {/* Scene chapters quick-jump strip */}
      {scenes.length > 1 && (
        <div className="flex items-center gap-1 overflow-x-auto pb-0.5">
          <span className="text-[10px] font-mono text-cf-dim shrink-0 pr-1">
            Chapters:
          </span>
          {scenes.slice(0, 12).map((sc, i) => (
            <button
              key={i}
              type="button"
              onClick={() => onSeek(sc.start, true)}
              className="shrink-0 px-2 py-0.5 rounded text-[10px] font-mono tabular-nums bg-cf-panel hover:bg-cf-raised text-cf-muted hover:text-cf-accent border border-cf-border transition-colors"
            >
              {fmtTime(sc.start)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
