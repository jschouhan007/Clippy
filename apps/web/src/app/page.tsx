"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Sparkles,
  Play,
  Check,
  ArrowRight,
  Scissors,
  Captions,
  Video,
  Users,
  Zap,
  Loader2,
} from "lucide-react";
import { api } from "@/lib/api";
import { PublicLandingData } from "@/types";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useStudio } from "@/components/providers/StudioProvider";

export default function PublicLandingPage() {
  const { user } = useStudio();
  const [data, setData] = useState<PublicLandingData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .getPublicLanding()
      .then(setData)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const site = data?.site;
  const plans = data?.plans || [];
  const showcase = data?.showcase_clips || [];

  const primaryHref = user
    ? user.is_admin || user.entitlement?.has_access
      ? "/studio"
      : "/plans"
    : "/signup";

  return (
    <div className="space-y-20 pb-12">
      {/* Hero Section */}
      <section className="relative pt-6 sm:pt-12 pb-6 text-center max-w-4xl mx-auto space-y-6">
        <div className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-cf-moss border border-cf-accent/35 text-xs font-mono text-cf-accent">
          <Sparkles className="w-3.5 h-3.5" />
          <span>{site?.hero_badge || "Autonomous AI Video Clipping SaaS"}</span>
        </div>

        <h1 className="text-3xl sm:text-5xl lg:text-6xl font-extrabold tracking-[-0.03em] text-cf-text leading-[1.08]">
          {site?.hero_title || "Turn Long Videos Into Viral Shorts in Minutes."}
        </h1>

        <p className="text-base sm:text-lg text-cf-muted max-w-2xl mx-auto leading-relaxed">
          {site?.hero_subtitle ||
            "ClipCat AI finds your highest-retention moments, tracks every speaker smoothly, burns trending kinetic captions, and exports platform-ready 9:16 Reels, Shorts, and TikToks."}
        </p>

        <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
          <Link href={primaryHref}>
            <Button size="lg">
              {user
                ? user.is_admin || user.entitlement?.has_access
                  ? "Open Creator Studio"
                  : "Choose Subscription Plan"
                : site?.cta_primary_text || "Start Creating Clips"}
              <ArrowRight className="w-4 h-4" />
            </Button>
          </Link>

          <Link href="#showcase">
            <Button variant="secondary" size="lg">
              <Play className="w-4 h-4" />
              Watch Clips Cut With ClipCat
            </Button>
          </Link>
        </div>

        {!user && (
          <p className="text-xs text-cf-dim">
            Already have an account?{" "}
            <Link href="/login" className="text-cf-accent hover:underline font-medium">
              Sign in with Email or Google →
            </Link>
          </p>
        )}
      </section>

      {/* Capability Strip */}
      <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          {
            icon: Scissors,
            title: "AI Viral Discovery",
            desc: "Automatically extracts high-retention hooks with strict <60s Shorts/Reels cap mode.",
          },
          {
            icon: Users,
            title: "Smooth Face Tracking",
            desc: "Speaker-aware 9:16 crop, two-person split screen, or blurred cinema fit.",
          },
          {
            icon: Captions,
            title: "19 Pop Caption Styles",
            desc: "Hormozi, TikTok Pop, Neon Glow & live custom font-size preview before export.",
          },
          {
            icon: Zap,
            title: "Fast Local & GPU Export",
            desc: "Multi-platform framing (9:16, 1:1, 16:9), custom branding & batch URL import.",
          },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <Card key={item.title} className="p-5 space-y-2.5 bg-cf-panel/90">
              <div className="w-9 h-9 rounded-lg bg-cf-moss border border-cf-accent/30 flex items-center justify-center text-cf-accent">
                <Icon className="w-4 h-4" />
              </div>
              <h3 className="text-sm font-bold text-cf-text">{item.title}</h3>
              <p className="text-xs text-cf-muted leading-relaxed">{item.desc}</p>
            </Card>
          );
        })}
      </section>

      {/* Showcase Clips Section */}
      <section id="showcase" className="space-y-6 scroll-mt-20">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
          <div>
            <span className="text-[11px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
              Real Results
            </span>
            <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-cf-text mt-1">
              Clips Cut With ClipCat AI
            </h2>
          </div>
        </div>

        {loading ? (
          <div className="flex justify-center py-12">
            <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
          </div>
        ) : showcase.length === 0 ? (
          <Card className="p-10 text-center border-dashed border-cf-border bg-cf-panel/60 space-y-2">
            <Video className="w-8 h-8 text-cf-dim mx-auto" />
            <p className="text-sm font-semibold text-cf-text">Showcase Gallery Ready</p>
            <p className="text-xs text-cf-muted max-w-md mx-auto">
              Curated showcase clips cut with ClipCat AI will appear here soon.
            </p>
          </Card>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
            {showcase.map((clip) => (
              <Card key={clip.id} className="overflow-hidden flex flex-col bg-cf-panel">
                <div className="bg-black aspect-[9/16] max-h-[380px] flex items-center justify-center border-b border-cf-border">
                  <video
                    src={clip.video_url}
                    poster={clip.thumbnail_url || undefined}
                    controls
                    playsInline
                    preload="metadata"
                    className="w-full h-full object-contain"
                  />
                </div>
                <div className="p-4 space-y-2 flex-1 flex flex-col justify-between">
                  <div>
                    <div className="flex items-center justify-between gap-2 text-[10px] font-mono">
                      <span className="px-2 py-0.5 rounded bg-cf-moss border border-cf-accent/30 text-cf-accent">
                        {clip.category}
                      </span>
                      <span className="text-cf-dim">
                        {clip.aspect_ratio}
                        {clip.duration_seconds ? ` · ${Math.round(clip.duration_seconds)}s` : ""}
                      </span>
                    </div>
                    <h3 className="text-sm font-bold text-cf-text mt-2 line-clamp-1">
                      {clip.title}
                    </h3>
                    {clip.description && (
                      <p className="text-xs text-cf-muted mt-1 line-clamp-2">{clip.description}</p>
                    )}
                  </div>
                  <div className="pt-2 border-t border-cf-border/60 text-[11px] font-mono text-cf-accent">
                    {clip.views_label}
                  </div>
                </div>
              </Card>
            ))}
          </div>
        )}
      </section>

      {/* Subscription Pricing Section */}
      <section id="pricing" className="space-y-6 scroll-mt-20">
        <div className="text-center max-w-2xl mx-auto space-y-2">
          <span className="text-[11px] font-mono uppercase tracking-wider text-cf-accent font-semibold">
            Simple Plans
          </span>
          <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-cf-text">
            Pick a Subscription &amp; Start Clipping
          </h2>
          <p className="text-sm text-cf-muted">
            Sign in with Email or Google, select a plan, and unlock full access to ClipCat AI Studio.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {plans.map((plan) => {
            const isPopular = plan.id === "pro";
            const priceUsd = (plan.price_monthly_cents / 100).toFixed(0);
            return (
              <Card
                key={plan.id}
                className={`p-6 flex flex-col justify-between gap-6 ${
                  isPopular ? "border-cf-accent/60 bg-cf-moss/45 shadow-xl" : ""
                }`}
              >
                <div className="space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-lg font-bold text-cf-text">{plan.name}</h3>
                    {isPopular && (
                      <span className="cf-badge-mono bg-cf-accent text-cf-accent-ink border-transparent font-bold">
                        Popular
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-cf-muted">{plan.tagline}</p>

                  <div className="flex items-baseline gap-1 pt-1">
                    <span className="text-3xl font-extrabold font-mono text-cf-text">
                      ${priceUsd}
                    </span>
                    <span className="text-xs text-cf-dim font-mono">/ month</span>
                  </div>

                  <ul className="space-y-2 pt-2 border-t border-cf-border/70">
                    {plan.features.map((feat) => (
                      <li key={feat} className="flex items-start gap-2 text-xs text-cf-text">
                        <Check className="w-3.5 h-3.5 text-cf-accent shrink-0 mt-0.5" />
                        <span>{feat}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <Link href={user ? `/plans?plan=${plan.id}` : `/signup?plan=${plan.id}`}>
                  <Button
                    className="w-full"
                    variant={isPopular ? "primary" : "secondary"}
                    size="lg"
                  >
                    {user ? `Select ${plan.name}` : `Start with ${plan.name}`}
                  </Button>
                </Link>
              </Card>
            );
          })}
        </div>
      </section>

      {/* Footer */}
      <footer className="pt-8 border-t border-cf-border flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-cf-dim">
        <div>© {new Date().getFullYear()} ClipCat AI — Autonomous Video Shorts Studio</div>
        <div className="flex items-center gap-4">
          {site?.support_email && <span>Support: {site.support_email}</span>}
          <Link href="/login" className="hover:text-cf-accent transition-colors">
            Sign In
          </Link>
          <Link href="/plans" className="hover:text-cf-accent transition-colors">
            Plans
          </Link>
        </div>
      </footer>
    </div>
  );
}
