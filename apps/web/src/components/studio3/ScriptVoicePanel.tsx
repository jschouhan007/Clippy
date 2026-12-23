"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Link2,
  Loader2,
  Mic,
  Play,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
  Volume2,
  Wand2,
} from "lucide-react";
import { api } from "@/lib/api";
import {
  Studio2EngineSpec,
  Studio3Job,
  Studio3Language,
  Studio3NarrationScript,
  Studio3PanelRecord,
  Studio3PresetId,
  Studio3ScriptBeat,
  Studio3ScriptBeatRole,
  Studio3StorySummary,
  Studio3VoiceSpec,
} from "@/types";
import { Button } from "@/components/ui/button";
import { TunnelAudio } from "@/components/ui/TunnelMedia";
import { useStudio } from "@/components/providers/StudioProvider";

const PRESETS: { id: Studio3PresetId; label: string }[] = [
  { id: "recap_narrator", label: "Recap Narrator" },
  { id: "pov", label: "POV" },
  { id: "villain", label: "Villain / Anti-Hero" },
  { id: "hype", label: "Hype Action" },
  { id: "emotional", label: "Emotional" },
  { id: "comedy", label: "Comedy" },
  { id: "mystery", label: "Mystery" },
];

const EMOTIONS = ["intense", "hype", "shock", "anger", "mystery", "emotional", "sadness", "comedy"];

const ROLES: Studio3ScriptBeatRole[] = [
  "hook",
  "setup",
  "escalation",
  "twist",
  "cliffhanger",
  "loop",
];

interface ScriptVoicePanelProps {
  job: Studio3Job;
  story: Studio3StorySummary | null;
  script: Studio3NarrationScript | null;
  selectedPanelId: string | null;
  busy: boolean;
  onSelectPanel: (panelId: string) => void;
  onScriptChange: (next: Studio3NarrationScript) => void;
  onJobUpdate: (next: Studio3Job) => void;
  onNextStep?: () => void;
}

export function ScriptVoicePanel({
  job,
  story,
  script,
  selectedPanelId,
  busy,
  onSelectPanel,
  onScriptChange,
  onJobUpdate,
  onNextStep,
}: ScriptVoicePanelProps) {
  const { toast } = useStudio();

  // Generator settings
  const [preset, setPreset] = useState<Studio3PresetId>(script?.preset || job.settings.preset);
  const [language, setLanguage] = useState<Studio3Language>(script?.language || job.settings.language);
  const [durationSec, setDurationSec] = useState<number>(
    script?.target_duration_sec || job.settings.target_duration_sec || 45
  );
  const [loopEnding, setLoopEnding] = useState<boolean>(
    script?.loop_ending ?? job.settings.loop_ending ?? false
  );
  const [partIndex, setPartIndex] = useState<number>(script?.part_index || 1);
  const [totalParts, setTotalParts] = useState<number>(script?.total_parts || 1);
  const [customInstruction, setCustomInstruction] = useState<string>(
    script?.custom_instruction || job.settings.custom_instruction || ""
  );

  // Local editable script draft
  const [draft, setDraft] = useState<Studio3NarrationScript | null>(script);
  const [dirty, setDirty] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [regenLineId, setRegenLineId] = useState<string | null>(null);
  const [voicingLineId, setVoicingLineId] = useState<string | null>(null);
  const [synthesizingAll, setSynthesizingAll] = useState(false);
  const [skipWordAlign, setSkipWordAlign] = useState<boolean>(
    job.settings.burn_captions === false
  );

  // Voice & engines
  const [voices, setVoices] = useState<Studio3VoiceSpec[]>([]);
  const [engines, setEngines] = useState<Studio2EngineSpec[]>([]);
  const [voiceId, setVoiceId] = useState<string>(script?.voice_id || job.settings.voice_id || "male_deep");
  const [voiceEngine, setVoiceEngine] = useState<string>(
    script?.voice_engine || job.settings.voice_engine || "auto"
  );
  const [voiceSpeed, setVoiceSpeed] = useState<number>(
    script?.voice_speed || job.settings.voice_speed || 1.04
  );
  const [pitchSt, setPitchSt] = useState<number>(
    script?.voice_pitch_semitones ?? job.settings.voice_pitch_semitones ?? 0
  );
  const [voiceMode, setVoiceMode] = useState<"single_narrator" | "multi_character">(
    script?.voice_mode || job.settings.voice_mode || "single_narrator"
  );
  const [charVoices, setCharVoices] = useState<Record<string, string>>(
    script?.character_voices || {}
  );
  const [pronDict, setPronDict] = useState<Record<string, string>>(script?.pronunciation_dict || {});
  const [newTerm, setNewTerm] = useState("");
  const [newPhonetic, setNewPhonetic] = useState("");

  // Preview audio player
  const [previewingVoice, setPreviewingVoice] = useState(false);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [linePlayingUrl, setLinePlayingUrl] = useState<string | null>(null);
  const lineAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    setDraft(script);
    setDirty(false);
    if (script) {
      setPreset(script.preset);
      setLanguage(script.language);
      setDurationSec(script.target_duration_sec);
      setLoopEnding(script.loop_ending);
      setPartIndex(script.part_index);
      setTotalParts(script.total_parts);
      setCustomInstruction(script.custom_instruction);
      setVoiceId(script.voice_id);
      setVoiceEngine(script.voice_engine);
      setVoiceSpeed(script.voice_speed);
      setPitchSt(script.voice_pitch_semitones);
      setVoiceMode(script.voice_mode);
      setCharVoices(script.character_voices || {});
      setPronDict(script.pronunciation_dict || {});
    }
  }, [script]);

  useEffect(() => {
    let active = true;
    api
      .getStudio3Voices(language)
      .then((res) => {
        if (!active) return;
        setVoices(res.voices || []);
        setEngines(res.engines || []);
        if (res.voices?.length && !res.voices.some((v) => v.id === voiceId)) {
          setVoiceId(res.voices[0].id);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [language, voiceId]);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const activePanelsById = useMemo(() => {
    const map = new Map<string, Studio3PanelRecord>();
    for (const p of job.panels) map.set(p.id, p);
    return map;
  }, [job.panels]);

  const uniqueSpeakers = useMemo(() => {
    const set = new Set<string>(["Narrator"]);
    if (story?.characters) {
      for (const c of story.characters) {
        if (c.name) set.add(c.name);
      }
    }
    if (draft?.lines) {
      for (const l of draft.lines) {
        if (l.speaker) set.add(l.speaker);
      }
    }
    return Array.from(set);
  }, [story, draft]);

  const commitDraft = (next: Studio3NarrationScript) => {
    setDraft(next);
    setDirty(true);
    onScriptChange(next);
  };

  const buildMergedScriptPayload = (base: Studio3NarrationScript): Studio3NarrationScript => ({
    ...base,
    preset,
    language,
    target_duration_sec: durationSec,
    loop_ending: loopEnding,
    part_index: partIndex,
    total_parts: totalParts,
    custom_instruction: customInstruction,
    voice_id: voiceId,
    voice_engine: voiceEngine,
    voice_speed: voiceSpeed,
    voice_pitch_semitones: pitchSt,
    voice_mode: voiceMode,
    character_voices: charVoices,
    pronunciation_dict: pronDict,
  });

  const handleGenerate = async () => {
    setGenerating(true);
    try {
      const res = await api.generateStudio3Script(job.job_id, {
        preset,
        target_duration_sec: durationSec,
        language,
        custom_instruction: customInstruction,
        loop_ending: loopEnding,
        part_index: partIndex,
        total_parts: totalParts,
      });
      setDraft(res.script);
      setDirty(false);
      onScriptChange(res.script);
      if (res.job) onJobUpdate(res.job);
      toast.success(`Generated ${res.script.lines.length} script beats with ${res.script.hook_options.length} hooks`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Script generation failed");
    } finally {
      setGenerating(false);
    }
  };

  const handleSaveScript = async (): Promise<Studio3NarrationScript | null> => {
    if (!draft) return null;
    setSaving(true);
    try {
      const payload = buildMergedScriptPayload(draft);
      const res = await api.saveStudio3Script(job.job_id, payload);
      setDraft(res.script);
      setDirty(false);
      onScriptChange(res.script);
      toast.success("Script & pronunciation dict saved");
      return res.script;
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to save script");
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleSelectHook = (hookIdx: number) => {
    if (!draft) return;
    const hookText = draft.hook_options[hookIdx];
    if (!hookText) return;
    const nextLines = draft.lines.map((line, idx) =>
      idx === 0 || line.role === "hook"
        ? idx === 0
          ? { ...line, text: hookText, audio_path: null, audio_duration: 0 }
          : line
        : line
    );
    commitDraft({
      ...draft,
      selected_hook_index: hookIdx,
      lines: nextLines,
    });
  };

  const updateLine = (lineId: string, patch: Partial<Studio3ScriptBeat>) => {
    if (!draft) return;
    commitDraft({
      ...draft,
      lines: draft.lines.map((l) => (l.id === lineId ? { ...l, ...patch } : l)),
    });
  };

  const togglePanelLink = (lineId: string, pid: string) => {
    if (!draft) return;
    const target = draft.lines.find((l) => l.id === lineId);
    if (!target) return;
    const has = target.panel_ids.includes(pid);
    const nextIds = has
      ? target.panel_ids.filter((id) => id !== pid)
      : [...target.panel_ids, pid];
    updateLine(lineId, { panel_ids: nextIds });
  };

  const handleRegenLine = async (lineId: string) => {
    if (!draft) return;
    if (dirty) {
      await handleSaveScript();
    }
    setRegenLineId(lineId);
    try {
      const res = await api.regenerateStudio3Line(job.job_id, lineId, customInstruction);
      setDraft(res.script);
      setDirty(false);
      onScriptChange(res.script);
      toast.success("Regenerated line");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Line regeneration failed");
    } finally {
      setRegenLineId(null);
    }
  };

  const handlePreviewVoice = async () => {
    setPreviewingVoice(true);
    try {
      const blob = await api.previewStudio3Voice(voiceId, {
        language,
        speed: voiceSpeed,
        pitch_semitones: pitchSt,
        emotion: draft?.lines[0]?.emotion || "intense",
        tts_provider: voiceEngine,
      });
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      const url = URL.createObjectURL(blob);
      setPreviewUrl(url);
      setTimeout(() => {
        previewAudioRef.current?.play().catch(() => {});
      }, 40);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Voice preview failed");
    } finally {
      setPreviewingVoice(false);
    }
  };

  const handleSynthesizeLine = async (lineId: string) => {
    if (!draft) return;
    if (dirty) {
      await handleSaveScript();
    }
    setVoicingLineId(lineId);
    try {
      const res = await api.synthesizeStudio3Voice(job.job_id, {
        voice_id: voiceId,
        voice_engine: voiceEngine,
        voice_speed: voiceSpeed,
        voice_pitch_semitones: pitchSt,
        voice_mode: voiceMode,
        character_voices: charVoices,
        pronunciation_dict: pronDict,
        line_ids: [lineId],
        skip_word_align: skipWordAlign,
      });
      if (res.script) {
        setDraft(res.script);
        setDirty(false);
        onScriptChange(res.script);
      }
      if (res.job) onJobUpdate(res.job);
      toast.success("Line voice synthesized");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Line synthesis failed");
    } finally {
      setVoicingLineId(null);
    }
  };

  const handleSynthesizeAll = async () => {
    if (!draft) return;
    if (dirty) {
      const saved = await handleSaveScript();
      if (!saved) return;
    }
    setSynthesizingAll(true);
    try {
      const res = await api.synthesizeStudio3Voice(job.job_id, {
        voice_id: voiceId,
        voice_engine: voiceEngine,
        voice_speed: voiceSpeed,
        voice_pitch_semitones: pitchSt,
        voice_mode: voiceMode,
        character_voices: charVoices,
        pronunciation_dict: pronDict,
        line_ids: null,
        skip_word_align: skipWordAlign,
      });
      if (res.job) onJobUpdate(res.job);
      toast.success("Voice synthesis started...");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start voice synthesis");
    } finally {
      setSynthesizingAll(false);
    }
  };

  const handleAddPronunciation = () => {
    const k = newTerm.trim();
    const v = newPhonetic.trim();
    if (!k || !v) return;
    const next = { ...pronDict, [k]: v };
    setPronDict(next);
    setNewTerm("");
    setNewPhonetic("");
    if (draft) {
      commitDraft({ ...draft, pronunciation_dict: next });
    }
  };

  const playLineAudio = (line: Studio3ScriptBeat) => {
    if (!line.audio_path) return;
    const url = api.getStudio3AudioUrl(job.job_id, line.audio_path, String(Date.now()));
    setLinePlayingUrl(url);
    setTimeout(() => {
      lineAudioRef.current?.play().catch(() => {});
    }, 30);
  };

  const addCustomLine = () => {
    if (!draft) return;
    const nextId = `b${draft.lines.length + 1}_${Math.random().toString(36).slice(2, 6)}`;
    const newBeat: Studio3ScriptBeat = {
      id: nextId,
      order: draft.lines.length,
      role: "escalation",
      text: "",
      panel_ids: selectedPanelId ? [selectedPanelId] : [],
      speaker: "Narrator",
      voice_id: voiceId,
      emotion: "intense",
      pause_after_sec: 0.18,
      audio_path: null,
      audio_duration: 0,
      word_timings: [],
      timing_kind: "estimated",
      tts_provider: "",
    };
    commitDraft({ ...draft, lines: [...draft.lines, newBeat] });
  };

  const removeLine = (lineId: string) => {
    if (!draft || draft.lines.length <= 1) return;
    const nextLines = draft.lines
      .filter((l) => l.id !== lineId)
      .map((l, idx) => ({ ...l, order: idx }));
    commitDraft({ ...draft, lines: nextLines });
  };

  return (
    <div className="space-y-4 text-xs">
      {/* 1. Script Generator Controls */}
      <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <span className="font-bold text-cf-text flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-cf-accent" />
            Preset Script Writer
          </span>
          <span className="text-[10px] font-mono text-cf-dim">
            {draft ? `${draft.lines.length} beats · ${draft.generator}` : "Ready"}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Storytelling Preset</label>
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value as Studio3PresetId)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {PRESETS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Language</label>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value as Studio3Language)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              <option value="en">English</option>
              <option value="hi">Hindi (हिन्दी)</option>
              <option value="hinglish">Hinglish (Romanized)</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Length (sec)</label>
            <input
              type="number"
              min={15}
              max={180}
              step={5}
              value={durationSec}
              onChange={(e) =>
                setDurationSec(Math.max(15, Math.min(180, Number(e.target.value) || 45)))
              }
              className="cf-input py-1.5 text-xs mt-0.5"
            />
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Part</label>
            <input
              type="number"
              min={1}
              max={Math.max(1, totalParts)}
              value={partIndex}
              onChange={(e) => setPartIndex(Math.max(1, Number(e.target.value) || 1))}
              className="cf-input py-1.5 text-xs mt-0.5"
            />
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Of Total Parts</label>
            <input
              type="number"
              min={1}
              max={6}
              value={totalParts}
              onChange={(e) => {
                const n = Math.max(1, Math.min(6, Number(e.target.value) || 1));
                setTotalParts(n);
                if (partIndex > n) setPartIndex(n);
              }}
              className="cf-input py-1.5 text-xs mt-0.5"
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-[11px] text-cf-text cursor-pointer pt-0.5">
          <input
            type="checkbox"
            checked={loopEnding}
            onChange={(e) => setLoopEnding(e.target.checked)}
            className="accent-[#c1fb79]"
          />
          <span>Seamless Loop Ending (last beat feeds cleanly back into Hook)</span>
        </label>

        <input
          type="text"
          value={customInstruction}
          onChange={(e) => setCustomInstruction(e.target.value)}
          placeholder="Optional tone note (e.g. emphasize betrayal, faster twist)..."
          className="cf-input py-1.5 text-xs"
        />

        <Button
          size="sm"
          onClick={handleGenerate}
          disabled={generating || busy || job.panels.length === 0}
          className="w-full"
        >
          {generating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Wand2 className="w-3.5 h-3.5" />}
          {draft ? "Regenerate Script & Hooks" : "Generate Script & 4 Hooks"}
        </Button>
      </div>

      {/* 2. Hook Options (3-5 selectable) */}
      {draft && draft.hook_options.length > 0 && (
        <div className="p-3 rounded-xl bg-cf-deep/80 border border-cf-border space-y-2">
          <div className="text-[11px] font-bold text-cf-text">
            Pick Opening Hook (First 2 Seconds)
          </div>
          <div className="space-y-1.5">
            {draft.hook_options.map((hk, idx) => {
              const active = draft.selected_hook_index === idx;
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => handleSelectHook(idx)}
                  className={`w-full text-left p-2 rounded-lg border transition text-[11px] leading-snug ${
                    active
                      ? "border-cf-accent bg-cf-moss/35 text-cf-text"
                      : "border-cf-border bg-cf-surface/40 text-cf-muted hover:text-cf-text"
                  }`}
                >
                  <span className="font-mono text-[10px] text-cf-accent mr-1.5">H{idx + 1}</span>
                  {hk}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* 3. Editable Script Lines with Panel Linking & Single-Line Regen */}
      {draft && (
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="font-bold text-cf-text">
              Editable Beats ({draft.lines.length})
            </span>
            <div className="flex items-center gap-1.5">
              <Button size="sm" variant="secondary" onClick={addCustomLine}>
                <Plus className="w-3 h-3" />
                Add Beat
              </Button>
              <Button
                size="sm"
                onClick={handleSaveScript}
                disabled={saving || !dirty}
              >
                {saving ? <Loader2 className="w-3 h-3 animate-spin" /> : <Save className="w-3 h-3" />}
                {dirty ? "Save*" : "Saved"}
              </Button>
            </div>
          </div>

          <div className="space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
            {draft.lines.map((line, idx) => (
              <div
                key={line.id}
                className="p-2.5 rounded-xl bg-cf-deep/75 border border-cf-border space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] font-mono font-bold text-cf-dim">#{idx + 1}</span>
                    <select
                      value={line.role}
                      onChange={(e) =>
                        updateLine(line.id, { role: e.target.value as Studio3ScriptBeatRole })
                      }
                      className="bg-cf-surface border border-cf-border rounded px-1.5 py-0.5 text-[10px] font-mono text-cf-accent uppercase"
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      value={line.speaker}
                      onChange={(e) => updateLine(line.id, { speaker: e.target.value })}
                      className="bg-cf-surface border border-cf-border rounded px-1.5 py-0.5 text-[10px] w-24 text-cf-text"
                      title="Speaker name"
                    />
                  </div>

                  <div className="flex items-center gap-1">
                    {line.audio_path && (
                      <button
                        type="button"
                        onClick={() => playLineAudio(line)}
                        className="p-1 rounded border border-cf-accent/40 text-cf-accent hover:bg-cf-moss/40"
                        title={`Play line (${line.audio_duration.toFixed(1)}s · ${line.tts_provider})`}
                      >
                        <Play className="w-3 h-3" />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => handleSynthesizeLine(line.id)}
                      disabled={voicingLineId === line.id || busy}
                      className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-accent"
                      title="Synthesize only this line"
                    >
                      {voicingLineId === line.id ? (
                        <Loader2 className="w-3 h-3 animate-spin" />
                      ) : (
                        <Mic className="w-3 h-3" />
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleRegenLine(line.id)}
                      disabled={regenLineId === line.id || busy}
                      className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-accent"
                      title="Regenerate only this line"
                    >
                      {regenLineId === line.id ? (
                        <Loader2 className="w-3 h-3 animate-spin" />
                      ) : (
                        <RefreshCw className="w-3 h-3" />
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => removeLine(line.id)}
                      disabled={draft.lines.length <= 1}
                      className="p-1 rounded border border-cf-border text-cf-muted hover:text-cf-error disabled:opacity-30"
                      title="Remove line"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                </div>

                <textarea
                  rows={2}
                  value={line.text}
                  onChange={(e) => updateLine(line.id, { text: e.target.value })}
                  className="w-full rounded-lg bg-cf-surface border border-cf-border px-2.5 py-1.5 text-xs text-cf-text focus:outline-none focus:border-cf-accent"
                />

                <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
                  <div className="flex items-center gap-1.5">
                    <select
                      value={line.emotion}
                      onChange={(e) => updateLine(line.id, { emotion: e.target.value })}
                      className="bg-cf-surface border border-cf-border rounded px-1.5 py-0.5 text-[10px] text-cf-muted"
                    >
                      {EMOTIONS.map((em) => (
                        <option key={em} value={em}>
                          {em}
                        </option>
                      ))}
                    </select>
                    <label className="flex items-center gap-1 text-cf-dim font-mono">
                      Pause
                      <input
                        type="range"
                        min={0}
                        max={1.2}
                        step={0.05}
                        value={line.pause_after_sec}
                        onChange={(e) =>
                          updateLine(line.id, { pause_after_sec: Number(e.target.value) })
                        }
                        className="w-16 accent-[#c1fb79]"
                      />
                      <span>{line.pause_after_sec.toFixed(2)}s</span>
                    </label>
                  </div>

                  {line.audio_duration > 0 && (
                    <span className="font-mono text-cf-accent">
                      {line.audio_duration.toFixed(1)}s · {line.timing_kind}
                    </span>
                  )}
                </div>

                {/* Linked Panel Pills */}
                <div className="flex flex-wrap items-center gap-1 pt-0.5">
                  <Link2 className="w-3 h-3 text-cf-dim shrink-0" />
                  {line.panel_ids.map((pid) => {
                    const p = activePanelsById.get(pid);
                    return (
                      <span
                        key={pid}
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-cf-surface border border-cf-border text-[10px] font-mono text-cf-text"
                      >
                        <button
                          type="button"
                          onClick={() => onSelectPanel(pid)}
                          className="hover:text-cf-accent"
                          title="Jump preview to this panel"
                        >
                          {p ? `#${p.order + 1}` : pid}
                        </button>
                        <button
                          type="button"
                          onClick={() => togglePanelLink(line.id, pid)}
                          className="text-cf-dim hover:text-cf-error"
                          title="Unlink panel"
                        >
                          ×
                        </button>
                      </span>
                    );
                  })}
                  {selectedPanelId && !line.panel_ids.includes(selectedPanelId) && (
                    <button
                      type="button"
                      onClick={() => togglePanelLink(line.id, selectedPanelId)}
                      className="px-1.5 py-0.5 rounded border border-dashed border-cf-accent/40 text-[10px] font-mono text-cf-accent hover:bg-cf-moss/25"
                    >
                      + Link Selected Panel
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 4. Voice Picker, Speed/Pitch, Multi-Character Map & Pronunciation Dictionary */}
      <div className="p-3 rounded-xl bg-cf-deep/90 border border-cf-border space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="font-bold text-cf-text flex items-center gap-1.5">
            <Volume2 className="w-3.5 h-3.5 text-cf-accent" />
            TTS Voice Studio (Studio 1 & 2 Engines)
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={handlePreviewVoice}
            disabled={previewingVoice}
          >
            {previewingVoice ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <Play className="w-3 h-3" />
            )}
            Preview Voice
          </Button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] font-mono text-cf-dim">Voice ({language.toUpperCase()})</label>
            <select
              value={voiceId}
              onChange={(e) => setVoiceId(e.target.value)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} ({v.gender})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[10px] font-mono text-cf-dim">TTS Model / Engine</label>
            <select
              value={voiceEngine}
              onChange={(e) => setVoiceEngine(e.target.value)}
              className="cf-input py-1.5 text-xs mt-0.5"
            >
              {engines.map((eng) => (
                <option key={eng.id} value={eng.id}>
                  {eng.name}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <div className="flex justify-between text-[10px] font-mono text-cf-dim">
              <span>Speed</span>
              <span className="text-cf-text">{voiceSpeed.toFixed(2)}×</span>
            </div>
            <input
              type="range"
              min={0.75}
              max={1.45}
              step={0.02}
              value={voiceSpeed}
              onChange={(e) => setVoiceSpeed(Number(e.target.value))}
              className="w-full accent-[#c1fb79]"
            />
          </div>
          <div>
            <div className="flex justify-between text-[10px] font-mono text-cf-dim">
              <span>Pitch</span>
              <span className="text-cf-text">
                {pitchSt > 0 ? `+${pitchSt}` : pitchSt} st
              </span>
            </div>
            <input
              type="range"
              min={-6}
              max={6}
              step={0.5}
              value={pitchSt}
              onChange={(e) => setPitchSt(Number(e.target.value))}
              className="w-full accent-[#c1fb79]"
            />
          </div>
        </div>

        {/* Single vs Multi-Character Mode */}
        <div className="flex gap-2">
          {(["single_narrator", "multi_character"] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setVoiceMode(m)}
              className={`flex-1 py-1.5 rounded-lg border text-[11px] font-medium transition ${
                voiceMode === m
                  ? "border-cf-accent bg-cf-moss/35 text-cf-accent"
                  : "border-cf-border text-cf-muted hover:text-cf-text"
              }`}
            >
              {m === "single_narrator" ? "Single Narrator" : "Multi-Character Cast"}
            </button>
          ))}
        </div>

        {voiceMode === "multi_character" && (
          <div className="p-2 rounded-lg bg-cf-surface/60 border border-cf-border space-y-1.5">
            <div className="text-[10px] font-mono text-cf-dim">Character Voice Mapping</div>
            {uniqueSpeakers.map((spk) => (
              <div key={spk} className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-cf-text truncate">{spk}</span>
                <select
                  value={charVoices[spk] || voiceId}
                  onChange={(e) =>
                    setCharVoices((prev) => ({ ...prev, [spk]: e.target.value }))
                  }
                  className="bg-cf-deep border border-cf-border rounded px-2 py-1 text-[11px] text-cf-text"
                >
                  {voices.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.name}
                    </option>
                  ))}
                </select>
              </div>
            ))}
          </div>
        )}

        {/* Pronunciation Dictionary */}
        <details className="rounded-lg bg-cf-surface/40 border border-cf-border p-2">
          <summary className="cursor-pointer text-[11px] font-medium text-cf-text">
            Pronunciation Dictionary ({Object.keys(pronDict).length})
          </summary>
          <div className="pt-2 space-y-1.5">
            {Object.entries(pronDict).map(([term, phon]) => (
              <div key={term} className="flex items-center justify-between gap-2 text-[11px]">
                <span className="font-mono text-cf-text">
                  {term} → <span className="text-cf-accent">{phon}</span>
                </span>
                <button
                  type="button"
                  onClick={() => {
                    const copy = { ...pronDict };
                    delete copy[term];
                    setPronDict(copy);
                    if (draft) commitDraft({ ...draft, pronunciation_dict: copy });
                  }}
                  className="text-cf-error hover:underline text-[10px]"
                >
                  Remove
                </button>
              </div>
            ))}
            <div className="grid grid-cols-5 gap-1.5 pt-1">
              <input
                type="text"
                value={newTerm}
                onChange={(e) => setNewTerm(e.target.value)}
                placeholder="Name (e.g. Sung)"
                className="col-span-2 cf-input py-1 text-[11px]"
              />
              <input
                type="text"
                value={newPhonetic}
                onChange={(e) => setNewPhonetic(e.target.value)}
                placeholder="Spoken (Soong)"
                className="col-span-2 cf-input py-1 text-[11px]"
              />
              <Button size="sm" variant="secondary" onClick={handleAddPronunciation}>
                Add
              </Button>
            </div>
          </div>
        </details>

        {previewUrl && (
          <div className="pt-1">
            <div className="text-[10px] font-mono text-cf-dim mb-1">Voice Preview Sample</div>
            <audio ref={previewAudioRef} controls src={previewUrl} className="w-full h-8" />
          </div>
        )}

        <label className="flex items-center gap-2 text-[11px] text-cf-muted cursor-pointer pt-1">
          <input
            type="checkbox"
            checked={skipWordAlign}
            onChange={(e) => setSkipWordAlign(e.target.checked)}
            className="accent-[#c1fb79]"
          />
          <span>No Captions / Skip Whisper Word-Align STT (Faster TTS)</span>
        </label>

        <Button
          size="sm"
          onClick={handleSynthesizeAll}
          disabled={!draft || synthesizingAll || busy}
          className="w-full"
        >
          {synthesizingAll ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Mic className="w-3.5 h-3.5" />
          )}
          Synthesize All Voice Lines ({draft?.lines.length || 0})
        </Button>

        {draft?.preview_audio_path && (
          <div className="p-2.5 rounded-xl bg-cf-moss/25 border border-cf-accent/35 space-y-1.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-bold text-cf-accent flex items-center gap-1.5">
                <CheckCircle2 className="w-3.5 h-3.5" />
                Combined Narration Ready
              </span>
              <span className="font-mono text-cf-text">
                {draft.total_audio_duration.toFixed(1)}s
              </span>
            </div>
            <TunnelAudio
              controls
              src={api.getStudio3AudioUrl(job.job_id, draft.preview_audio_path, draft.updated_at)}
              className="w-full h-8"
            />
          </div>
        )}

        {linePlayingUrl && (
          <TunnelAudio ref={lineAudioRef} src={linePlayingUrl} autoPlay className="hidden" />
        )}
      </div>

      {onNextStep && (
        <button
          type="button"
          onClick={!draft ? handleGenerate : !draft.preview_audio_path ? handleSynthesizeAll : onNextStep}
          disabled={generating || synthesizingAll || busy || job.panels.length === 0}
          className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-[#c1fb79] to-[#72f5a8] text-[#08130c] font-bold text-xs flex items-center justify-center gap-2 shadow-[0_0_24px_-6px_rgba(193,251,121,0.75)] hover:brightness-105 disabled:opacity-45 transition"
        >
          <span>
            {!draft
              ? "Next: Generate Script & 4 Hooks"
              : !draft.preview_audio_path
              ? "Next: Synthesize All Voice Lines"
              : "Next: Continue to Video Render (Phase 4)"}
          </span>
          <ArrowRight className="w-4 h-4" />
        </button>
      )}
    </div>
  );
}
