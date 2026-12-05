"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import React, { useEffect, useState } from "react";
import {
  Sparkles,
  Video,
  BarChart3,
  Palette,
  Cpu,
  Zap,
  Sun,
  Moon,
  Plus,
  X,
  CheckCircle2,
  AlertCircle,
  Shield,
  CreditCard,
  LogOut,
  LogIn,
  Laptop,
  Cloud,
} from "lucide-react";
import { api } from "@/lib/api";
import { ProviderStatus } from "@/types";
import { useStudio } from "@/components/providers/StudioProvider";

export const Header: React.FC = () => {
  const pathname = usePathname();
  const router = useRouter();
  const {
    theme,
    toggleTheme,
    user,
    authLoading,
    logout,
    computeTarget,
    hostedFrontend,
    localBackendOnline,
    switchComputeTarget,
  } = useStudio();
  const [status, setStatus] = useState<ProviderStatus | null>(null);
  const [showDiag, setShowDiag] = useState(false);
  const [diag, setDiag] = useState<Record<string, unknown> | null>(null);
  const [transCap, setTransCap] = useState<{ argos_installed: boolean; installed_pairs: string[]; llm_available: boolean } | null>(null);

  useEffect(() => {
    if (!user) {
      setStatus(null);
      return;
    }
    setDiag(null);
    api.getProviderStatus().then(setStatus).catch(() => {});
  }, [user?.id, computeTarget]);

  const openDiagnostics = async () => {
    if (!user?.is_admin) return;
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

  const handleLogout = async () => {
    await logout();
    router.push("/");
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

  const isLanding = pathname === "/";
  const hasToolAccess = Boolean(user?.is_admin || user?.entitlement?.has_access);
  const newVideoHref = hasToolAccess ? "/projects/new" : "/plans";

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
                ClipCat
              </span>
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-cf-accent">
                AI
              </span>
            </div>
          </Link>

          {user && hasToolAccess ? (
            <nav className="flex items-center gap-1">
              {navLink("/studio", "Studio", Video)}
              {navLink("/presets", "Presets", Palette)}
              {navLink("/analytics", "Analytics", BarChart3)}
              {!user.is_admin && navLink("/plans", "Plans", CreditCard)}
              {user.is_admin && !isLanding && navLink("/admin", "Admin", Shield)}
            </nav>
          ) : user ? (
            <nav className="flex items-center gap-1">
              <Link
                href="/#showcase"
                className="hidden sm:inline-flex px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium text-cf-muted hover:text-cf-text hover:bg-cf-raised/60 transition-colors"
              >
                Showcase
              </Link>
              <Link
                href="/#pricing"
                className="hidden sm:inline-flex px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium text-cf-muted hover:text-cf-text hover:bg-cf-raised/60 transition-colors"
              >
                Pricing
              </Link>
              {navLink("/plans", "Plans", CreditCard)}
            </nav>
          ) : (
            <nav className="hidden sm:flex items-center gap-1">
              <Link
                href="/#showcase"
                className="px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium text-cf-muted hover:text-cf-text hover:bg-cf-raised/60 transition-colors"
              >
                Showcase
              </Link>
              <Link
                href="/#pricing"
                className="px-3 py-1.5 rounded-lg text-xs sm:text-sm font-medium text-cf-muted hover:text-cf-text hover:bg-cf-raised/60 transition-colors"
              >
                Pricing
              </Link>
            </nav>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {user?.is_admin && !isLanding && hostedFrontend && (
            <button
              type="button"
              onClick={() => switchComputeTarget(computeTarget === "local" ? "cloud" : "local")}
              title={
                computeTarget === "local"
                  ? "Using your Local PC Engine (click to switch back to Render Cloud)"
                  : localBackendOnline
                  ? "Local PC Engine detected on 127.0.0.1:8000 — click to accelerate renders on your PC + GPU"
                  : "Using Render Cloud — run your local backend on 127.0.0.1:8000 then click to accelerate"
              }
              className={`hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-mono font-medium border cursor-pointer transition-colors ${
                computeTarget === "local"
                  ? "bg-cf-moss text-cf-accent border-cf-accent/45 hover:border-cf-accent"
                  : "bg-cf-panel text-cf-muted border-cf-border hover:text-cf-text hover:bg-cf-raised"
              }`}
            >
              {computeTarget === "local" ? (
                <>
                  <Laptop className="w-3 h-3 text-cf-accent" />
                  <span>Local PC</span>
                </>
              ) : (
                <>
                  <Cloud className="w-3 h-3 text-cf-dim" />
                  <span>Cloud</span>
                  {localBackendOnline && (
                    <span className="w-1.5 h-1.5 rounded-full bg-cf-accent" title="Local PC ready" />
                  )}
                </>
              )}
            </button>
          )}
          {user?.is_admin && !isLanding && status && (
            <button
              type="button"
              onClick={openDiagnostics}
              title={`Encoder: ${status.hw_encoder || "libx264"} | Whisper: ${status.whisper_model} | Click for Admin Diagnostics`}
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
                  <span>Admin · Unlimited</span>
                </>
              )}
            </button>
          )}

          {user && !user.is_admin && (
            <Link
              href="/plans"
              className={`hidden md:inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-mono border transition-colors ${
                user.entitlement?.has_access
                  ? "bg-cf-moss text-cf-accent border-cf-accent/35"
                  : "bg-cf-panel text-cf-warn border-cf-warn/40"
              }`}
            >
              <span>
                {user.entitlement?.has_access
                  ? `${user.entitlement.plan_name || "Pro"} · ${
                      user.entitlement.clips_limit < 0
                        ? "∞"
                        : `${user.entitlement.clips_used}/${user.entitlement.clips_limit}`
                    }`
                  : "Free · Upgrade"}
              </span>
            </Link>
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

          {!authLoading && user ? (
            <>
              {hasToolAccess ? (
                <Link
                  href={newVideoHref}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 active:bg-cf-accent/80 text-cf-accent-ink text-xs sm:text-sm font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55"
                >
                  <Plus className="w-4 h-4" />
                  <span className="hidden sm:inline">New Video</span>
                </Link>
              ) : (
                <Link
                  href="/plans"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 active:bg-cf-accent/80 text-cf-accent-ink text-xs sm:text-sm font-semibold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55"
                >
                  <CreditCard className="w-4 h-4" />
                  <span className="hidden sm:inline">Unlock Studio</span>
                </Link>
              )}
              <button
                type="button"
                onClick={handleLogout}
                title={`Signed in as ${user.email} · Sign out`}
                className="p-2 rounded-lg border border-cf-border bg-cf-panel hover:bg-cf-raised text-cf-muted hover:text-cf-error transition-colors"
                aria-label="Sign out"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </>
          ) : !authLoading ? (
            <div className="flex items-center gap-2">
              <Link
                href="/login"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-cf-border bg-cf-panel hover:bg-cf-raised text-cf-text text-xs sm:text-sm font-medium transition-colors"
              >
                <LogIn className="w-3.5 h-3.5" />
                Sign In
              </Link>
              <Link
                href="/signup"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-cf-accent hover:bg-cf-accent/90 text-cf-accent-ink text-xs sm:text-sm font-semibold transition-colors"
              >
                Get Started
              </Link>
            </div>
          ) : null}
        </div>
      </div>

      {showDiag && user?.is_admin && (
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
