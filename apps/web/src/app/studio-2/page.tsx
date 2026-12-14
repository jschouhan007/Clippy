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
} from "lucide-react";
import { api } from "@/lib/api";
import { NarratorVoiceSpec, Project } from "@/types";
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
      const url = await api.previewStudio2Voice(voice.id);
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
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-5 border-b border-cf-border">
        <div className="space-y-1">
          <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-cf-moss border border-cf-accent/35 text-[11px] font-mono font-semibold text-cf-accent uppercase tracking-wider">
            <Mic className="w-3 h-3" />
            Creator Studio No. 2
          </div>
          <h1 className="text-2xl sm:text-[26px] font-bold tracking-[-0.025em] text-cf-text">
            AI High-Retention Narrator Studio
          </h1>
          <p className="text-sm text-cf-muted max-w-2xl">
            Reads spoken video dialogues, authors a gripping retention storytelling script, voices it with 6 offline neural AI voices (4 Male, 2 Female), and cuts fast trending visuals with transitions, VFX, and jumpy TTS-synced captions.
          </p>
        </div>

        <Link href="/projects/new">
          <Button size="lg">
            <Plus className="w-4 h-4" />
            Import New Video
          </Button>
        </Link>
      </div>

      {/* 6 Built-in Offline Neural Voices Preview Bar */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5">
        {voices.map((v) => (
          <Card key={v.id} className="p-4 flex flex-col justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-semibold text-cf-text">{v.name}</span>
                <span className="cf-badge-mono text-[10px] uppercase bg-cf-deep border-cf-border text-cf-accent">
                  {v.gender}
                </span>
              </div>
              <p className="text-xs text-cf-muted">{v.tagline}</p>
            </div>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => playVoiceSample(v)}
              disabled={previewingId === v.id}
              className="w-full"
            >
              {previewingId === v.id ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin text-cf-accent" />
              ) : (
                <Volume2 className="w-3.5 h-3.5 text-cf-accent" />
              )}
              Audition {v.gender === "male" ? "Male" : "Female"} Voice
            </Button>
          </Card>
        ))}
      </div>

      {/* Project Selection Grid */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-bold text-cf-text flex items-center gap-2">
            <Wand2 className="w-4 h-4 text-cf-accent" />
            Choose a Video Project for Studio 2 ({readyProjects.length})
          </h2>
          <Link href="/" className="text-xs text-cf-accent hover:underline">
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
              <Link key={proj.id} href={`/projects/${proj.id}/studio-2`}>
                <Card className="p-4 h-full flex flex-col justify-between gap-3 hover:border-cf-accent/55 transition-colors cursor-pointer group">
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2 text-[11px] font-mono text-cf-dim">
                      <span className="inline-flex items-center gap-1">
                        <Video className="w-3.5 h-3.5 text-cf-accent" />
                        {proj.width && proj.height ? `${proj.width}×${proj.height}` : "Ready"}
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Clock className="w-3 h-3" />
                        {fmtDur(proj.duration)}
                      </span>
                    </div>
                    <h3 className="text-sm font-semibold text-cf-text group-hover:text-cf-accent transition-colors line-clamp-2">
                      {proj.name}
                    </h3>
                  </div>

                  <div className="flex items-center justify-between pt-2 border-t border-cf-border/60 text-xs font-semibold text-cf-accent">
                    <span>Open in Creator Studio 2</span>
                    <ArrowRight className="w-3.5 h-3.5 group-hover:translate-x-0.5 transition-transform" />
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
