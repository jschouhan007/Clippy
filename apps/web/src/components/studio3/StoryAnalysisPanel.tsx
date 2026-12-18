"use client";

import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  BookMarked,
  CheckCircle2,
  Loader2,
  MessageSquareText,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Users,
} from "lucide-react";
import {
  Studio3AnalysisDocument,
  Studio3PanelAnalysis,
  Studio3SeriesBible,
  Studio3StorySummary,
} from "@/types";
import { Button } from "@/components/ui/button";

interface StoryAnalysisPanelProps {
  analysis: Studio3AnalysisDocument | null;
  story: Studio3StorySummary | null;
  seriesBible: Studio3SeriesBible | null;
  selectedPanelId: string | null;
  saving: boolean;
  analyzing: boolean;
  onSelectPanel: (panelId: string) => void;
  onRunAnalyze: () => void;
  onSaveStory: (
    nextAnalysis: Studio3AnalysisDocument | null,
    nextStory: Studio3StorySummary | null
  ) => Promise<void>;
  onNextStep?: () => void;
  nextStepLabel?: string;
}

export const StoryAnalysisPanel: React.FC<StoryAnalysisPanelProps> = ({
  analysis,
  story,
  seriesBible,
  selectedPanelId,
  saving,
  analyzing,
  onSelectPanel,
  onRunAnalyze,
  onSaveStory,
  onNextStep,
  nextStepLabel = "Next: Generate Script & Voice",
}) => {
  const [draftStory, setDraftStory] = useState<Studio3StorySummary | null>(story);
  const [draftAnalysis, setDraftAnalysis] = useState<Studio3AnalysisDocument | null>(analysis);
  const [subView, setSubView] = useState<"story" | "panel" | "bible">("story");

  useEffect(() => {
    setDraftStory(story);
  }, [story]);

  useEffect(() => {
    setDraftAnalysis(analysis);
  }, [analysis]);

  if (!draftStory && !draftAnalysis) {
    return (
      <div className="py-10 px-4 text-center space-y-3 border border-dashed border-cf-border rounded-2xl text-xs text-cf-muted">
        <Sparkles className="w-6 h-6 text-cf-accent mx-auto" />
        <p className="font-semibold text-cf-text">OCR &amp; Story Analysis Not Run Yet</p>
        <p className="leading-relaxed">
          Click below to stitch slices, filter blank/half-cut gaps, run RapidOCR, send panels to Nemotron Vision for graphic/face curation, and build your chapter story + Series Bible.
        </p>
        <Button size="sm" onClick={onRunAnalyze} disabled={analyzing}>
          {analyzing ? (
            <>
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
              Analyzing...
            </>
          ) : (
            <>
              <Sparkles className="w-3.5 h-3.5" />
              Analyze Chapter Story
            </>
          )}
        </Button>
      </div>
    );
  }

  const panelEntry: Studio3PanelAnalysis | undefined = draftAnalysis?.panels.find(
    (p) => p.panel_id === selectedPanelId
  );

  const updateSelectedPanelAnalysis = (patch: Partial<Studio3PanelAnalysis>) => {
    if (!draftAnalysis || !selectedPanelId) return;
    setDraftAnalysis({
      ...draftAnalysis,
      panels: draftAnalysis.panels.map((p) =>
        p.panel_id === selectedPanelId ? { ...p, ...patch } : p
      ),
    });
  };

  return (
    <div className="space-y-3 text-xs">
      {/* Meta & Save Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1 bg-cf-deep p-1 rounded-lg border border-cf-border">
          <button
            type="button"
            onClick={() => setSubView("story")}
            className={`px-2 py-1 rounded text-[11px] font-medium ${
              subView === "story" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
            }`}
          >
            Story Arc
          </button>
          <button
            type="button"
            onClick={() => setSubView("panel")}
            className={`px-2 py-1 rounded text-[11px] font-medium ${
              subView === "panel" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
            }`}
          >
            Panel OCR ({selectedPanelId || "—"})
          </button>
          <button
            type="button"
            onClick={() => setSubView("bible")}
            className={`px-2 py-1 rounded text-[11px] font-medium ${
              subView === "bible" ? "bg-cf-raised text-cf-accent" : "text-cf-muted hover:text-cf-text"
            }`}
          >
            Series Bible
          </button>
        </div>

        <span className="text-[11px] font-mono text-cf-dim">
          Edit summary, conflict &amp; OCR below before saving
        </span>
      </div>

      {/* Generator & Low-confidence indicator */}
      {draftAnalysis && (
        <div className="p-2.5 rounded-xl bg-cf-deep/80 border border-cf-border flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono">
          <span className="text-cf-muted">
            Vision: <strong className="text-cf-accent">{draftAnalysis.model_used || draftAnalysis.generator}</strong>
          </span>
          <span className="text-cf-dim">
            {draftAnalysis.hero_panel_ids.length} hero · {draftAnalysis.filtered_panel_ids.length} blank/cut filtered
          </span>
        </div>
      )}

      {draftStory && draftStory.low_confidence_panels.length > 0 && (
        <div className="p-2.5 rounded-xl border border-amber-500/35 bg-amber-950/20 space-y-1.5">
          <div className="text-[11px] font-semibold text-amber-300 flex items-center gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            Low-Confidence Panels (Click to Inspect &amp; Correct)
          </div>
          <div className="flex flex-wrap gap-1">
            {draftStory.low_confidence_panels.slice(0, 12).map((pid) => (
              <button
                key={pid}
                type="button"
                onClick={() => {
                  onSelectPanel(pid);
                  setSubView("panel");
                }}
                className="px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/40 text-[10px] font-mono text-amber-200 hover:bg-amber-500/30"
              >
                {pid}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* SUBVIEW 1: STORY ARC */}
      {subView === "story" && draftStory && (
        <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
          <div>
            <label className="cf-label">Chapter Summary (Editable)</label>
            <textarea
              rows={3}
              value={draftStory.summary}
              onChange={(e) => setDraftStory({ ...draftStory, summary: e.target.value })}
              className="cf-input text-xs"
            />
          </div>

          <div className="grid grid-cols-1 gap-2">
            <div>
              <label className="cf-label">Core Conflict</label>
              <input
                type="text"
                value={draftStory.conflict}
                onChange={(e) => setDraftStory({ ...draftStory, conflict: e.target.value })}
                className="cf-input text-xs"
              />
            </div>
            <div>
              <label className="cf-label">Twist / Turning Point</label>
              <input
                type="text"
                value={draftStory.twist}
                onChange={(e) => setDraftStory({ ...draftStory, twist: e.target.value })}
                className="cf-input text-xs"
              />
            </div>
            <div>
              <label className="cf-label">Cliffhanger</label>
              <input
                type="text"
                value={draftStory.cliffhanger}
                onChange={(e) => setDraftStory({ ...draftStory, cliffhanger: e.target.value })}
                className="cf-input text-xs"
              />
            </div>
          </div>

          {/* Characters */}
          <div className="space-y-1.5 pt-2 border-t border-cf-border/70">
            <div className="flex items-center justify-between">
              <span className="font-bold text-cf-text flex items-center gap-1.5">
                <Users className="w-3.5 h-3.5 text-cf-accent" />
                Characters ({draftStory.characters.length})
              </span>
              <button
                type="button"
                onClick={() =>
                  setDraftStory({
                    ...draftStory,
                    characters: [...draftStory.characters, { name: "New Character", look: "", role: "", aliases: [] }],
                  })
                }
                className="text-[11px] text-cf-accent hover:underline flex items-center gap-0.5"
              >
                <Plus className="w-3 h-3" /> Add
              </button>
            </div>
            {draftStory.characters.map((ch, idx) => (
              <div key={idx} className="p-2 rounded-xl bg-cf-deep border border-cf-border space-y-1.5">
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={ch.name}
                    onChange={(e) => {
                      const next = [...draftStory.characters];
                      next[idx] = { ...ch, name: e.target.value };
                      setDraftStory({ ...draftStory, characters: next });
                    }}
                    placeholder="Name"
                    className="cf-input text-xs font-semibold flex-1"
                  />
                  <input
                    type="text"
                    value={ch.role}
                    onChange={(e) => {
                      const next = [...draftStory.characters];
                      next[idx] = { ...ch, role: e.target.value };
                      setDraftStory({ ...draftStory, characters: next });
                    }}
                    placeholder="Role"
                    className="cf-input text-xs flex-1"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      setDraftStory({
                        ...draftStory,
                        characters: draftStory.characters.filter((_, i) => i !== idx),
                      })
                    }
                    className="p-1.5 text-cf-dim hover:text-cf-error"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
                <input
                  type="text"
                  value={ch.look}
                  onChange={(e) => {
                    const next = [...draftStory.characters];
                    next[idx] = { ...ch, look: e.target.value };
                    setDraftStory({ ...draftStory, characters: next });
                  }}
                  placeholder="Visual look (hair, outfit, aura...)"
                  className="cf-input text-[11px]"
                />
              </div>
            ))}
          </div>

          {/* Ordered Events */}
          <div className="space-y-1.5 pt-2 border-t border-cf-border/70">
            <span className="font-bold text-cf-text block">
              Chapter Events in Order ({draftStory.events.length})
            </span>
            {draftStory.events.map((ev, idx) => (
              <div key={idx} className="p-2.5 rounded-xl bg-cf-deep border border-cf-border space-y-1.5">
                <div className="flex items-center justify-between text-[10px] font-mono text-cf-dim">
                  <span>Event #{ev.order} · {ev.emotion || "story"}</span>
                  <div className="flex flex-wrap gap-1">
                    {ev.panel_ids.map((pid) => (
                      <button
                        key={pid}
                        type="button"
                        onClick={() => onSelectPanel(pid)}
                        className="px-1.5 py-0.2 rounded bg-cf-panel border border-cf-border text-cf-accent hover:border-cf-accent"
                      >
                        {pid}
                      </button>
                    ))}
                  </div>
                </div>
                <textarea
                  rows={2}
                  value={ev.summary}
                  onChange={(e) => {
                    const next = [...draftStory.events];
                    next[idx] = { ...ev, summary: e.target.value };
                    setDraftStory({ ...draftStory, events: next });
                  }}
                  className="cf-input text-xs"
                />
              </div>
            ))}
          </div>
        </div>
      )}

      {/* SUBVIEW 2: SELECTED PANEL DIALOGUE & CURATION */}
      {subView === "panel" && (
        <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
          {!panelEntry ? (
            <p className="text-cf-muted py-6 text-center">
              Select a panel in the left tray to view &amp; edit its dialogue and AI curation.
            </p>
          ) : (
            <>
              <div className="p-2.5 rounded-xl bg-cf-deep border border-cf-border flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono">
                <span className="text-cf-accent font-bold">
                  {panelEntry.panel_id} · {panelEntry.panel_category}
                </span>
                <span className="text-cf-muted">
                  Visual {panelEntry.visual_quality}/10 · Imp {panelEntry.importance}/10 · Conf {Math.round(panelEntry.confidence * 100)}%
                </span>
              </div>

              {panelEntry.curation_reason && (
                <div className="text-[11px] text-cf-muted bg-cf-deep/60 border border-cf-border rounded-xl px-2.5 py-2">
                  <strong className="text-cf-text">Curation Note:</strong> {panelEntry.curation_reason}
                </div>
              )}

              <div>
                <label className="cf-label">Panel Action / Visual Scene</label>
                <textarea
                  rows={2}
                  value={panelEntry.action}
                  onChange={(e) => updateSelectedPanelAnalysis({ action: e.target.value, confidence: 1.0 })}
                  className="cf-input text-xs"
                />
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="cf-label">Emotion</label>
                  <input
                    type="text"
                    value={panelEntry.emotion}
                    onChange={(e) => updateSelectedPanelAnalysis({ emotion: e.target.value })}
                    className="cf-input text-xs"
                  />
                </div>
                <div>
                  <label className="cf-label">Story Importance (1-10)</label>
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={panelEntry.importance}
                    onChange={(e) =>
                      updateSelectedPanelAnalysis({ importance: Math.max(1, Math.min(10, Number(e.target.value) || 5)) })
                    }
                    className="cf-input text-xs"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label className="cf-label mb-0 flex items-center gap-1">
                    <MessageSquareText className="w-3.5 h-3.5 text-cf-accent" />
                    Speech Bubbles &amp; Boxes
                  </label>
                  <button
                    type="button"
                    onClick={() =>
                      updateSelectedPanelAnalysis({
                        text: [...panelEntry.text, { speaker: "Character", line: "" }],
                        confidence: 1.0,
                      })
                    }
                    className="text-[11px] text-cf-accent hover:underline"
                  >
                    + Add Line
                  </button>
                </div>

                {panelEntry.text.length === 0 ? (
                  <p className="text-[11px] text-cf-dim">No dialogue extracted on this panel.</p>
                ) : (
                  panelEntry.text.map((dl, i) => (
                    <div key={i} className="flex gap-1.5 items-start">
                      <input
                        type="text"
                        value={dl.speaker}
                        onChange={(e) => {
                          const next = [...panelEntry.text];
                          next[i] = { ...dl, speaker: e.target.value };
                          updateSelectedPanelAnalysis({ text: next, confidence: 1.0 });
                        }}
                        placeholder="Speaker"
                        className="cf-input text-xs w-28 shrink-0"
                      />
                      <input
                        type="text"
                        value={dl.line}
                        onChange={(e) => {
                          const next = [...panelEntry.text];
                          next[i] = { ...dl, line: e.target.value };
                          updateSelectedPanelAnalysis({ text: next, confidence: 1.0 });
                        }}
                        placeholder="Dialogue text..."
                        className="cf-input text-xs flex-1"
                      />
                      <button
                        type="button"
                        onClick={() =>
                          updateSelectedPanelAnalysis({
                            text: panelEntry.text.filter((_, idx) => idx !== i),
                          })
                        }
                        className="p-1.5 text-cf-dim hover:text-cf-error"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))
                )}
              </div>

              {panelEntry.ocr_raw && (
                <div className="p-2 rounded-lg bg-cf-deep border border-cf-border text-[10px] font-mono text-cf-dim">
                  Raw OCR: {panelEntry.ocr_raw}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* SUBVIEW 3: SERIES BIBLE */}
      {subView === "bible" && (
        <div className="space-y-3 max-h-[520px] overflow-y-auto pr-1">
          <div className="flex items-center gap-2 font-bold text-cf-text">
            <BookMarked className="w-4 h-4 text-cf-accent" />
            Series Bible ({seriesBible?.title || draftStory?.title})
          </div>
          {!seriesBible ? (
            <p className="text-cf-muted">No prior chapters saved for this title yet.</p>
          ) : (
            <>
              <div className="space-y-1.5">
                <div className="text-[11px] font-mono text-cf-muted">Known Characters ({seriesBible.characters.length})</div>
                <div className="flex flex-wrap gap-1.5">
                  {seriesBible.characters.map((c, idx) => (
                    <span
                      key={idx}
                      className="px-2 py-1 rounded-lg bg-cf-deep border border-cf-border text-[11px]"
                    >
                      <strong className="text-cf-text">{c.name}</strong>
                      {c.role ? <span className="text-cf-dim"> · {c.role}</span> : null}
                    </span>
                  ))}
                </div>
              </div>
              <div className="space-y-1.5">
                <div className="text-[11px] font-mono text-cf-muted">Chapter Continuity Log</div>
                {seriesBible.past_events.map((ev, idx) => (
                  <div key={idx} className="p-2 rounded-xl bg-cf-deep border border-cf-border text-[11px] text-cf-muted flex gap-2">
                    <CheckCircle2 className="w-3.5 h-3.5 text-cf-accent shrink-0 mt-0.5" />
                    <span>{ev}</span>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      <div className="cf-step-footer">
        <Button
          size="sm"
          variant={onNextStep ? "secondary" : "primary"}
          disabled={saving}
          onClick={() => onSaveStory(draftAnalysis, draftStory)}
        >
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
          Save Story Edits
        </Button>
        {onNextStep && (
          <button
            type="button"
            onClick={onNextStep}
            disabled={analyzing || saving}
            className="cf-cta-next flex-1"
          >
            <span>{nextStepLabel}</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        )}
      </div>
    </div>
  );
};
