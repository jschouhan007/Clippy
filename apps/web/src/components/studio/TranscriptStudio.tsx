"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  Search,
  Scissors,
  Users,
  Save,
  Loader2,
  Edit3,
  Globe,
  Check,
  Sparkles,
  Copy,
} from "lucide-react";
import { api } from "@/lib/api";
import {
  DiarizationResult,
  TranscriptResponse,
  TranscriptSegmentItem,
} from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useStudio } from "@/components/providers/StudioProvider";

interface TranscriptStudioProps {
  projectId: string;
  currentTime: number;
  onSeek: (t: number) => void;
  onClipCreated: () => void;
  selectedClipId?: string | null;
}

const SPEAKER_BADGE_COLORS: Record<string, string> = {
  "Speaker 1": "bg-cf-moss text-cf-accent border-cf-accent/35",
  "Speaker 2": "bg-emerald-500/15 text-emerald-400 border-emerald-500/35",
  "Speaker 3": "bg-cf-warn/15 text-cf-warn border-cf-warn/35",
};

const TRANSLATE_LANGS = [
  { code: "es", label: "Spanish (Español)" },
  { code: "fr", label: "French (Français)" },
  { code: "de", label: "German (Deutsch)" },
  { code: "pt", label: "Portuguese (Português)" },
  { code: "hi", label: "Hindi (हिन्दी)" },
  { code: "ja", label: "Japanese (日本語)" },
  { code: "ko", label: "Korean (한국어)" },
  { code: "zh", label: "Chinese (中文)" },
  { code: "ar", label: "Arabic (العربية)" },
];

export const TranscriptStudio: React.FC<TranscriptStudioProps> = ({
  projectId,
  currentTime,
  onSeek,
  onClipCreated,
  selectedClipId,
}) => {
  const { toast } = useStudio();
  const [transcript, setTranscript] = useState<TranscriptResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [editMode, setEditMode] = useState(false);
  const [draftSegments, setDraftSegments] = useState<Record<number, string>>({});
  const [savingEdits, setSavingEdits] = useState(false);

  // Word range selection -> Create custom clip
  const [selStart, setSelStart] = useState<number | null>(null);
  const [selEnd, setSelEnd] = useState<number | null>(null);
  const [creatingClip, setCreatingClip] = useState(false);

  // Speaker Diarization
  const [diarizing, setDiarizing] = useState(false);
  const [diarizeInfo, setDiarizeInfo] = useState<DiarizationResult | null>(null);

  // Multi-language translation preview
  const [targetLang, setTargetLang] = useState("es");
  const [bilingual, setBilingual] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [translatedSrt, setTranslatedSrt] = useState<{
    srt: string;
    engine: string;
  } | null>(null);

  const loadTranscript = async () => {
    try {
      setLoading(true);
      setLoadError(null);
      const data = await api.getTranscript(projectId);
      setTranscript(data);
      const drafts: Record<number, string> = {};
      data.segments.forEach((s) => {
        drafts[s.id] = s.text;
      });
      setDraftSegments(drafts);
    } catch (err) {
      setTranscript(null);
      const statusCode = (err as { status?: number } | null)?.status;
      if (statusCode !== 404) {
        setLoadError(err instanceof Error ? err.message : "Failed to load transcript");
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadTranscript();
  }, [projectId]);

  const filteredSegments = useMemo(() => {
    if (!transcript) return [];
    const q = search.trim().toLowerCase();
    if (!q) return transcript.segments;
    return transcript.segments.filter((seg) =>
      seg.text.toLowerCase().includes(q)
    );
  }, [transcript, search]);

  const handleSaveTranscript = async () => {
    if (!transcript) return;
    try {
      setSavingEdits(true);
      const updated = transcript.segments.map((seg) => ({
        id: seg.id,
        text: draftSegments[seg.id] ?? seg.text,
      }));
      await api.updateTranscript(projectId, updated);
      toast.success("Transcript edits saved! Captions will use your updated text.");
      setEditMode(false);
      await loadTranscript();
    } catch (err: unknown) {
      toast.error(
        err instanceof Error ? err.message : "Failed to save transcript edits"
      );
    } finally {
      setSavingEdits(false);
    }
  };

  const handleWordClick = (
    wordStart: number,
    wordEnd: number,
    e: React.MouseEvent
  ) => {
    if (e.shiftKey) {
      if (selStart === null) {
        setSelStart(wordStart);
        setSelEnd(Math.max(wordStart + 0.2, wordEnd));
      } else {
        setSelEnd(Math.max(selStart + 0.2, wordEnd));
      }
    } else if (selStart !== null && selEnd === null && wordStart > selStart) {
      setSelEnd(wordEnd);
    } else {
      onSeek(wordStart);
    }
  };

  const handleSetSelectionEdge = (t: number, mode: "start" | "end") => {
    if (mode === "start") {
      setSelStart(t);
      if (selEnd !== null && selEnd <= t) setSelEnd(null);
    } else {
      setSelEnd(t);
    }
  };

  const selectedText = useMemo(() => {
    if (!transcript || selStart === null || selEnd === null) return "";
    return transcript.words
      .filter((w) => w.end >= selStart && w.start <= selEnd)
      .map((w) => w.word)
      .join(" ")
      .trim();
  }, [transcript, selStart, selEnd]);

  const handleCreateCustomClip = async () => {
    if (selStart === null || selEnd === null || selEnd <= selStart) return;
    try {
      setCreatingClip(true);
      await api.createCustomClip(projectId, {
        start: selStart,
        end: selEnd,
        text: selectedText || "Custom clip selection",
      });
      toast.success(`Custom clip created (${(selEnd - selStart).toFixed(1)}s)!`);
      setSelStart(null);
      setSelEnd(null);
      onClipCreated();
    } catch (err: unknown) {
      toast.error(
        err instanceof Error ? err.message : "Failed to create custom clip"
      );
    } finally {
      setCreatingClip(false);
    }
  };

  const handleDiarize = async () => {
    try {
      setDiarizing(true);
      const res = await api.diarizeProject(projectId, 2);
      setDiarizeInfo(res);
      toast.success(`Detected ${res.speaker_count} speaker(s) via ${res.method}.`);
      await loadTranscript();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Diarization failed");
    } finally {
      setDiarizing(false);
    }
  };

  const handleTranslatePreview = async () => {
    if (!selectedClipId) {
      toast.info(
        "Select a candidate clip card first to preview its translated subtitles."
      );
      return;
    }
    try {
      setTranslating(true);
      const res = await api.translateClip(
        projectId,
        selectedClipId,
        targetLang,
        bilingual
      );
      setTranslatedSrt({ srt: res.srt, engine: res.engine });
      if (res.engine === "untranslated") {
        toast.info(
          "Argos offline language pack not installed & no LLM configured — showing original text."
        );
      } else {
        toast.success(`Translated subtitles via ${res.engine}!`);
      }
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Translation failed");
    } finally {
      setTranslating(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-10 text-center space-y-2">
        <Loader2 className="w-6 h-6 animate-spin text-cf-accent mx-auto" />
        <p className="text-xs font-mono text-cf-muted">Loading cached transcript...</p>
      </Card>
    );
  }

  if (!transcript) {
    if (loadError) {
      return (
        <Card className="p-8 text-center space-y-3 border-cf-error/40 bg-cf-error/5">
          <p className="text-sm text-cf-error">{loadError}</p>
          <Button size="sm" variant="secondary" onClick={loadTranscript}>
            Retry
          </Button>
        </Card>
      );
    }
    return (
      <Card className="p-8 text-center space-y-2 border-dashed border-cf-border bg-cf-panel/70">
        <p className="text-sm text-cf-muted">
          No transcript yet. Click{" "}
          <strong className="text-cf-accent">Suggest Viral Clips</strong> to transcribe speech and unlock the Transcript Editor.
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <Card className="p-4 sm:p-5 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="w-4 h-4 text-cf-dim absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={`Search ${transcript.word_count} words in transcript...`}
              className="cf-input pl-10 py-2 rounded-full text-xs"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={handleDiarize}
              disabled={diarizing}
            >
              {diarizing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />
              ) : (
                <Users className="w-3.5 h-3.5 text-cf-accent" />
              )}
              Identify Speakers
            </Button>

            {editMode ? (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    const reset: Record<number, string> = {};
                    transcript.segments.forEach((s) => {
                      reset[s.id] = s.text;
                    });
                    setDraftSegments(reset);
                    setEditMode(false);
                  }}
                >
                  Cancel
                </Button>
                <Button
                  size="sm"
                  onClick={handleSaveTranscript}
                  disabled={savingEdits}
                >
                  {savingEdits ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Save className="w-3.5 h-3.5" />
                  )}
                  Save Corrections
                </Button>
              </>
            ) : (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setEditMode(true)}
              >
                <Edit3 className="w-3.5 h-3.5 text-cf-accent" />
                Edit Words
              </Button>
            )}
          </div>
        </div>

        {/* Speakers summary pill bar */}
        {diarizeInfo && diarizeInfo.speakers.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-[11px] pt-1">
            <span className="text-cf-dim font-mono">Speakers detected:</span>
            {diarizeInfo.speakers.map((spk) => (
              <span
                key={spk.speaker_id}
                className={`cf-badge-mono ${
                  SPEAKER_BADGE_COLORS[spk.label] ||
                  "bg-cf-raised text-cf-text border-cf-border"
                }`}
              >
                {spk.label} · {spk.total_seconds}s ({spk.segment_count} turns)
              </span>
            ))}
          </div>
        )}

        {/* Custom Clip Range Builder Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg bg-cf-deep border border-cf-border text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <Scissors className="w-3.5 h-3.5 text-cf-accent" />
            <span className="text-cf-muted">
              Click a word to seek · Set clip bounds:
            </span>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-6 px-2 text-[11px] font-mono tabular-nums"
              onClick={() => handleSetSelectionEdge(currentTime, "start")}
            >
              Mark Start (
              {selStart !== null
                ? `${selStart.toFixed(1)}s`
                : `${currentTime.toFixed(1)}s`}
              )
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-6 px-2 text-[11px] font-mono tabular-nums"
              onClick={() => handleSetSelectionEdge(currentTime, "end")}
            >
              Mark End (
              {selEnd !== null
                ? `${selEnd.toFixed(1)}s`
                : `${currentTime.toFixed(1)}s`}
              )
            </Button>
          </div>
          {selStart !== null && selEnd !== null && selEnd > selStart && (
            <Button
              size="sm"
              className="h-7 text-xs font-mono tabular-nums"
              onClick={handleCreateCustomClip}
              disabled={creatingClip}
            >
              {creatingClip ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              Create {(selEnd - selStart).toFixed(1)}s Clip
            </Button>
          )}
        </div>
      </Card>

      {/* Segments & Word Chips */}
      <Card className="p-4 max-h-[420px] overflow-y-auto space-y-2.5">
        {filteredSegments.map((seg: TranscriptSegmentItem) => {
          const isCurrentSeg =
            currentTime >= seg.start && currentTime <= seg.end;
          return (
            <div
              key={seg.id}
              className={`p-3 rounded-lg border transition-colors ${
                isCurrentSeg
                  ? "border-cf-accent/55 bg-cf-moss/55"
                  : "border-cf-border bg-cf-deep/65"
              }`}
            >
              <div className="flex items-center justify-between gap-2 mb-1.5 text-[11px]">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onSeek(seg.start)}
                    className="font-mono tabular-nums text-cf-accent hover:underline font-semibold"
                  >
                    {seg.start.toFixed(1)}s – {seg.end.toFixed(1)}s
                  </button>
                  {seg.speaker_id && (
                    <span
                      className={`cf-badge-mono ${
                        SPEAKER_BADGE_COLORS[seg.speaker_id] ||
                        "bg-cf-raised text-cf-text border-cf-border"
                      }`}
                    >
                      {seg.speaker_id}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-2 font-mono text-[10px]">
                  <button
                    type="button"
                    onClick={() => handleSetSelectionEdge(seg.start, "start")}
                    className="text-cf-dim hover:text-cf-accent transition-colors"
                  >
                    [In
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSetSelectionEdge(seg.end, "end")}
                    className="text-cf-dim hover:text-cf-accent transition-colors"
                  >
                    Out]
                  </button>
                </div>
              </div>

              {editMode ? (
                <textarea
                  rows={2}
                  value={draftSegments[seg.id] ?? seg.text}
                  onChange={(e) =>
                    setDraftSegments((prev) => ({
                      ...prev,
                      [seg.id]: e.target.value,
                    }))
                  }
                  className="cf-input p-2 text-xs"
                />
              ) : seg.words && seg.words.length > 0 ? (
                <div className="flex flex-wrap gap-1 leading-relaxed">
                  {seg.words.map((w, wi) => {
                    const txt = w.text || w.word || "";
                    const activeWord =
                      currentTime >= w.start && currentTime <= w.end;
                    const inSelection =
                      selStart !== null &&
                      selEnd !== null &&
                      w.end >= selStart &&
                      w.start <= selEnd;
                    const matchesSearch =
                      search.trim() !== "" &&
                      txt.toLowerCase().includes(search.trim().toLowerCase());
                    return (
                      <button
                        key={wi}
                        type="button"
                        onClick={(e) => handleWordClick(w.start, w.end, e)}
                        title={`Seek to ${w.start.toFixed(2)}s (Shift+click for range)`}
                        className={`px-1 py-0.5 rounded text-xs transition-colors ${
                          activeWord
                            ? "bg-cf-accent text-cf-accent-ink font-semibold"
                            : inSelection
                            ? "bg-cf-moss text-cf-accent border border-cf-accent/35"
                            : matchesSearch
                            ? "bg-cf-warn/25 text-cf-warn font-semibold"
                            : "text-cf-text hover:bg-cf-raised"
                        }`}
                      >
                        {txt}
                      </button>
                    );
                  })}
                </div>
              ) : (
                <p className="text-xs text-cf-text">{seg.text}</p>
              )}
            </div>
          );
        })}
      </Card>

      {/* Multi-Language Subtitle Translation Preview */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-cf-text">
            <Globe className="w-4 h-4 text-cf-accent" />
            Multi-Language Subtitles Preview (Argos / Local LLM)
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <select
              value={targetLang}
              onChange={(e) => setTargetLang(e.target.value)}
              className="cf-select w-auto px-2.5 py-1 text-xs"
            >
              {TRANSLATE_LANGS.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.label}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-1.5 text-xs text-cf-muted cursor-pointer select-none">
              <input
                type="checkbox"
                checked={bilingual}
                onChange={(e) => setBilingual(e.target.checked)}
                className="cf-checkbox"
              />
              Bilingual
            </label>
            <Button
              size="sm"
              variant="secondary"
              onClick={handleTranslatePreview}
              disabled={translating}
            >
              {translating ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />
              ) : (
                <Check className="w-3.5 h-3.5 text-cf-accent" />
              )}
              Preview Clip Translation
            </Button>
          </div>
        </div>
        {translatedSrt && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px] font-mono text-cf-dim">
              <span>Engine: {translatedSrt.engine}</span>
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard.writeText(translatedSrt.srt);
                  toast.success("Copied SRT to clipboard");
                }}
                className="inline-flex items-center gap-1 text-cf-accent hover:underline font-sans font-medium"
              >
                <Copy className="w-3 h-3" /> Copy SRT
              </button>
            </div>
            <pre className="p-3 rounded-lg bg-cf-deep border border-cf-border text-[11px] font-mono text-cf-text max-h-40 overflow-y-auto whitespace-pre-wrap">
              {translatedSrt.srt}
            </pre>
          </div>
        )}
      </Card>
    </div>
  );
};
