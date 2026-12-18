"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  Mic,
  Sparkles,
  Plus,
  Video,
  Clock,
  ArrowRight,
  Loader2,
  Volume2,
  Wand2,
  Square,
} from "lucide-react";
import { api } from "@/lib/api";
import { NarratorVoiceSpec, Project, SupportedLanguage } from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ScrollControls } from "@/components/ui/ScrollControls";
import { useStudio } from "@/components/providers/StudioProvider";

function fmtDur(sec?: number) {
  if (!sec) return "—";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function Studio2HubPage() {
  const { toast } = useStudio();
  const [projects, setProjects] = useState<Project[]>([]);
  const [voices, setVoices] = useState<NarratorVoiceSpec[]>([]);
  const [loading, setLoading] = useState(true);
  const [sampleLang, setSampleLang] = useState<SupportedLanguage>("en");
  const [previewingId, setPreviewingId] = useState<string | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    Promise.all([
      api.listProjects().catch(() => []),
      api.getStudio2Voices().catch(() => []),
    ])
      .then(([pList, vList]) => {
        setProjects(pList);
        setVoices(vList);
      })
      .finally(() => setLoading(false));
  }, []);

  const playVoiceSample = async (voice: NarratorVoiceSpec) => {
    if (previewAudioRef.current) {
      previewAudioRef.current.pause();
      previewAudioRef.current = null;
    }
    setPreviewingId(voice.id);
    try {
      const url = await api.previewStudio2Voice(
        voice.id,
        undefined,
        1.06,
        undefined,
        "auto",
        undefined,
        sampleLang
      );
      const audio = new Audio(url);
      previewAudioRef.current = audio;
      audio.onended = () => {
        URL.revokeObjectURL(url);
        if (previewAudioRef.current === audio) previewAudioRef.current = null;
      };
      await audio.play();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not play voice preview");
    } finally {
      setPreviewingId(null);
    }
  };

  const readyProjects = projects.filter(
    (p) => p.status === "ready" || p.status === "completed"
  );

  return (
    <div className="space-y-7 cf-animate-enter">
      {/* Studio 2 Hero */}
      <div className="relative overflow-hidden rounded-3xl border border-cf-border/90 bg-gradient-to-br from-cf-panel via-cf-panel to-cf-moss/50 p-6 sm:p-7 shadow-[0_20px_50px_-24px_rgba(0,0,0,0.65)]">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="space-y-2 max-w-2xl">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-cf-moss border border-cf-accent/35 text-[11px] font-mono font-semibold text-cf-accent uppercase tracking-wider">
              <Mic className="w-3 h-3" />
              Creator Studio No. 2
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.03em] text-cf-text">
              AI High-Retention Narrator Studio
            </h1>
            <p className="text-sm text-cf-muted leading-relaxed">
              Reads spoken video dialogues, authors a gripping retention storytelling script, voices it with 6 neural personas powered by Fish S3 Pro, HeyGen Voice Turbo, Kokoro or Windows Speech, and cuts trending visuals with jumpy TTS captions.
            </p>
          </div>

          <Link href="/projects/new" className="shrink-0">
            <Button size="lg">
              <Plus className="w-4 h-4" />
              Import New Video
            </Button>
          </Link>
        </div>
      </div>

      {/* 6 Built-in Neural Voices Audition Bar */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold uppercase tracking-wider text-cf-muted flex items-center gap-2">
            <Volume2 className="w-4 h-4 text-cf-accent" />
            Narrator Personas ({voices.length})
          </h2>
          <div className="flex items-center gap-2">
            <div className="flex items-center gap-1 bg-cf-deep p-1 rounded-full border border-cf-border text-xs">
              {(
                [
                  { id: "en", label: "English" },
                  { id: "hi", label: "Hindi (हिन्दी)" },
                ] as const
              ).map((l) => (
                <button
                  key={l.id}
                  type="button"
                  onClick={() => setSampleLang(l.id)}
                  className={`px-2.5 py-0.5 rounded-full font-medium transition-all cursor-pointer ${
                    sampleLang === l.id
                      ? "bg-cf-accent text-cf-accent-ink font-semibold"
                      : "text-cf-muted hover:text-cf-text"
                  }`}
                >
                  {l.label}
                </button>
              ))}
            </div>
            <span className="text-[11px] font-mono text-cf-dim">
              Switch API voice engine inside any Studio 2 workspace
            </span>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
          {voices.map((v) => {
            const playing = previewingId === v.id;
            return (
              <Card key={v.id} className="p-4 flex flex-col justify-between gap-3.5">
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-cf-text">{v.name}</span>
                    <span className="cf-badge-mono text-[10px] uppercase bg-cf-deep border-cf-border text-cf-accent">
                      {v.gender}
                    </span>
                  </div>
                  <p className="text-xs text-cf-muted leading-relaxed">{v.tagline}</p>
                </div>
                <Button
                  size="sm"
                  variant={playing ? "primary" : "secondary"}
                  onClick={() => playVoiceSample(v)}
                  disabled={playing}
                  className="w-full"
                >
                  {playing ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Volume2 className="w-3.5 h-3.5 text-cf-accent" />
                  )}
                  Audition {v.gender === "male" ? "Male" : "Female"} Voice
                </Button>
              </Card>
            );
          })}
        </div>
      </div>

      {/* Project Selection Grid */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-bold text-cf-text flex items-center gap-2">
            <Wand2 className="w-4 h-4 text-cf-accent" />
            Choose a Video Project for Studio 2 ({readyProjects.length})
          </h2>
          <Link href="/" className="text-xs font-medium text-cf-accent hover:underline">
            Back to Studio 1 Projects
          </Link>
        </div>

        {loading ? (
          <Card className="p-10 flex items-center justify-center gap-2 text-sm text-cf-muted">
            <Loader2 className="w-4 h-4 animate-spin text-cf-accent" />
            Loading local projects...
          </Card>
        ) : readyProjects.length === 0 ? (
          <Card className="p-10 text-center space-y-3 border-dashed">
            <Sparkles className="w-8 h-8 text-cf-accent mx-auto" />
            <div className="text-sm font-semibold text-cf-text">
              No ready video projects yet
            </div>
            <p className="text-xs text-cf-muted max-w-md mx-auto">
              Import or trim a local video or YouTube video first, then open it inside Creator Studio No. 2 to generate narrated trending reels.
            </p>
            <Link href="/projects/new" className="inline-block">
              <Button>
                <Plus className="w-4 h-4" />
                Import Video
              </Button>
            </Link>
          </Card>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {readyProjects.map((proj) => (
              <Link key={proj.id} href={`/projects/${proj.id}/studio-2`} className="group block">
                <Card hover className="p-5 h-full flex flex-col justify-between gap-4">
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between gap-2 text-[11px] font-mono text-cf-dim">
                      <span className="inline-flex items-center gap-1.5">
                        <Video className="w-3.5 h-3.5 text-cf-accent" />
                        {proj.width && proj.height ? `${proj.width}×${proj.height}` : "Ready"}
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Clock className="w-3 h-3" />
                        {fmtDur(proj.duration)}
                      </span>
                    </div>
                    <h3 className="text-sm font-bold text-cf-text group-hover:text-cf-accent transition-colors line-clamp-2">
                      {proj.name}
                    </h3>
                  </div>

                  <div className="flex items-center justify-between pt-3 border-t border-cf-border/70 text-xs font-semibold text-cf-accent">
                    <span>Open in Creator Studio 2</span>
                    <ArrowRight className="w-3.5 h-3.5 group-hover:translate-x-1 transition-transform" />
                  </div>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </div>

      <ScrollControls />
    </div>
  );
}
