"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import React, { useEffect, useState } from "react";
import { Sparkles, Video, BarChart3, Palette, Cpu, Zap, Sun, Moon, Plus, X, CheckCircle2, AlertCircle } from "lucide-react";
import { api } from "@/lib/api";
import { ProviderStatus } from "@/types";
import { useStudio } from "@/components/providers/StudioProvider";

export const Header: React.FC = () => {
  const pathname = usePathname();
  const { theme, toggleTheme } = useStudio();
  const [status, setStatus] = useState<ProviderStatus | null>(null);
  const [showDiag, setShowDiag] = useState(false);
  const [diag, setDiag] = useState<Record<string, unknown> | null>(null);
  const [transCap, setTransCap] = useState<{ argos_installed: boolean; installed_pairs: string[]; llm_available: boolean } | null>(null);

  useEffect(() => {
    api.getProviderStatus().then(setStatus).catch(() => {});
  }, []);

  const openDiagnostics = async () => {
    setShowDiag(true);
    if (!diag) {
      const [d, t] = await Promise.all([
        api.getDiagnostics().catch(() => null),
        api.getTranslationStatus().catch(() => null),
      ]);
      if (d) setDiag(d);
      if (t) setTransCap(t);
    }
  };

  const navLink = (
    href: string,
    label: string,
    Icon: React.ComponentType<{ className?: string }>
  ) => {
    const active = href === "/" ? pathname === "/" : pathname?.startsWith(href);
    return (
      <Link
        href={href}
        className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium border transition-colors ${
          active
            ? "bg-cf-raised text-cf-accent border-cf-accent/35"
            : "border-transparent text-cf-muted hover:text-cf-text hover:bg-cf-raised/60"
        }`}
      >
        <Icon className="w-4 h-4" />
        <span className="hidden sm:inline">{label}</span>
      </Link>
    );
  };

  return (
    <header className="border-b border-cf-border bg-cf-bg/92 backdrop-blur-md sticky top-0 z-50">
      <div className="max-w-[1380px] mx-auto px-4 sm:px-6 lg:px-8 h-14 flex items-center justify-between gap-4">
        <div className="flex items-center gap-5 sm:gap-6 min-w-0">
          <Link href="/" className="flex items-center gap-2.5 group shrink-0">
            <div className="w-8 h-8 rounded-lg bg-cf-raised border border-cf-accent/35 flex items-center justify-center transition-colors group-hover:border-cf-accent/70">
              <Sparkles className="w-4 h-4 text-cf-accent" />
            </div>
            <div className="leading-none flex items-baseline gap-1.5">
              <span className="font-bold text-base sm:text-lg tracking-[-0.025em] text-cf-text">
                ClipForge
              </span>
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-cf-accent">
                AI
              </span>
            </div>
          </Link>

          <nav className="flex items-center gap-1">
            {navLink("/", "Projects", Video)}
            {navLink("/presets", "Presets", Palette)}
            {navLink("/analytics", "Analytics", BarChart3)}
          </nav>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {status && (
            <button
              type="button"
              onClick={openDiagnostics}
              title={`Encoder: ${status.hw_encoder || "libx264"} | Whisper: ${status.whisper_model} | Click for System Diagnostics`}
              className={`hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-mono tabular-nums font-medium border cursor-pointer transition-colors ${
                status.gpu_accelerated
                  ? "bg-cf-moss text-cf-accent border-cf-accent/35 hover:border-cf-accent/65"
                  : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text hover:bg-cf-raised"
              }`}
            >
              {status.gpu_accelerated ? (
                <>
                  <Zap className="w-3 h-3 text-cf-accent" />
                  <span>GPU {status.hw_encoder?.replace("h264_", "").toUpperCase()}</span>
                </>
              ) : (
                <>
                  <Cpu className="w-3 h-3 text-cf-dim" />
                  <span>Local CPU · Zero Cost</span>
                </>
              )}
            </button>
          )}

          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Toggle theme"
            className="p-2 rounded-lg border border-cf-border bg-cf-panel hover:bg-cf-raised text-cf-muted hover:text-cf-text transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/40"
            title={theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode"}
          >
            {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>

          <Link
            href="/projects/new"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 active:bg-cf-accent/80 text-cf-accent-ink text-xs sm:text-sm font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55"
          >
            <Plus className="w-4 h-4" />
            <span className="hidden sm:inline">New Video</span>
          </Link>
        </div>
      </div>

      {showDiag && (
        <div className="fixed inset-0 z-[80] bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-cf-panel border border-cf-border rounded-xl max-w-lg w-full overflow-hidden shadow-2xl">
            <div className="px-5 py-3.5 border-b border-cf-border bg-cf-deep/75 flex items-center justify-between">
              <h3 className="text-sm font-semibold tracking-tight text-cf-text">
                System Diagnostics &amp; Engine Capabilities
              </h3>
              <button
                type="button"
                onClick={() => setShowDiag(false)}
                className="p-1 rounded-md text-cf-dim hover:text-cf-text hover:bg-cf-raised"
                aria-label="Close diagnostics"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-4 text-xs">
              {diag ? (
                <>
                  <div className="grid grid-cols-2 gap-2.5 font-mono">
                    <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">Encoder</div>
                      <div className="text-cf-text font-semibold mt-0.5">{String(diag.hw_encoder || "libx264")}</div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-cf-deep border border-cf-border">
                      <div className="text-cf-dim text-[10px] uppercase">Whisper</div>
                      <div className="text-cf-text font-semibold mt-0.5">{status?.whisper_model || "small"} ({status?.whisper_provider || "auto"})</div>
                    </div>
                  </div>
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-mono uppercase text-cf-muted">Tools</div>
                    {Array.isArray(diag.tools) && (diag.tools as { name: string; present: boolean; version?: string }[]).map((t) => (
                      <div key={t.name} className="flex items-center justify-between px-3 py-1.5 rounded bg-cf-deep border border-cf-border font-mono">
                        <span className="text-cf-text">{t.name}</span>
                        {t.present ? (
                          <span className="inline-flex items-center gap-1 text-cf-accent">
                            <CheckCircle2 className="w-3 h-3" /> Ready
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-cf-warn">
                            <AlertCircle className="w-3 h-3" /> Optional
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                  {transCap && (
                    <div className="p-3 rounded-lg bg-cf-deep border border-cf-border font-mono text-[11px] text-cf-muted">
                      Translation: Argos {transCap.argos_installed ? `installed (${transCap.installed_pairs.length} pairs)` : "not installed"} · LLM fallback {transCap.llm_available ? "enabled" : "disabled"}
                    </div>
                  )}
                </>
              ) : (
                <div className="py-6 text-center text-cf-muted font-mono">Loading diagnostics...</div>
              )}
            </div>
          </div>
        </div>
      )}
    </header>
  );
};
