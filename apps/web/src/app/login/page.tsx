"use client";

import React, { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Loader2, Lock, Mail, ArrowRight, Sparkles, AlertCircle } from "lucide-react";
import { api } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const nextParam = params.get("next");
  const oauthErr = params.get("error");

  const {
    refreshAuth,
    googleOAuthEnabled,
    toast,
    computeTarget,
    hostedFrontend,
    switchComputeTarget,
  } = useStudio();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(oauthErr);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await api.login({ email: email.trim(), password });
      await refreshAuth();
      toast.success(`Welcome back, ${res.user.full_name || res.user.email}!`);
      if (nextParam && nextParam.startsWith("/") && !nextParam.startsWith("//")) {
        router.push(nextParam);
      } else if (res.user.is_admin) {
        router.push("/admin");
      } else if (res.user.entitlement?.has_access) {
        router.push("/studio");
      } else {
        router.push("/plans");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Invalid email or password");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="max-w-md mx-auto py-8 sm:py-14">
      <Card className="p-6 sm:p-7 space-y-5">
        <div className="space-y-1.5 text-center">
          <div className="w-10 h-10 rounded-xl bg-cf-moss border border-cf-accent/35 flex items-center justify-center mx-auto text-cf-accent">
            <Sparkles className="w-5 h-5" />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-cf-text">Sign in to ClipCat AI</h1>
          <p className="text-xs text-cf-muted">
            Sign in to access Creator Studio and your video projects.
          </p>
        </div>

        {hostedFrontend && computeTarget === "local" && (
          <div className="p-2.5 rounded-lg bg-cf-moss/40 border border-cf-accent/35 text-[11px] font-mono text-cf-text flex items-center justify-between gap-2">
            <span>Local PC Engine (127.0.0.1:8000 · GPU)</span>
            <button
              type="button"
              onClick={() => switchComputeTarget("cloud")}
              className="text-cf-accent hover:underline shrink-0"
            >
              Use Cloud
            </button>
          </div>
        )}

        {errorMsg && (
          <div className="p-3 rounded-lg bg-cf-error/10 border border-cf-error/40 text-xs text-cf-error flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="cf-label">Email Address</label>
            <div className="relative">
              <Mail className="w-4 h-4 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="cf-input pl-9 py-2.5 text-sm"
              />
            </div>
          </div>

          <div>
            <label className="cf-label">Password</label>
            <div className="relative">
              <Lock className="w-4 h-4 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="cf-input pl-9 py-2.5 text-sm"
              />
            </div>
          </div>

          <Button type="submit" disabled={submitting} size="lg" className="w-full">
            {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />}
            Sign In
          </Button>
        </form>

        <div className="relative flex py-1 items-center">
          <div className="flex-grow border-t border-cf-border" />
          <span className="shrink mx-3 text-[11px] font-mono uppercase text-cf-dim">or</span>
          <div className="flex-grow border-t border-cf-border" />
        </div>

        {googleOAuthEnabled ? (
          <a
            href={api.getGoogleAuthUrl(nextParam || "/studio")}
            className="w-full inline-flex items-center justify-center gap-2.5 py-2.5 px-4 rounded-lg border border-cf-border bg-cf-panel hover:bg-cf-raised text-sm font-medium text-cf-text transition-colors"
          >
            <svg className="w-4 h-4" viewBox="0 0 24 24" aria-hidden="true">
              <path
                fill="#EA4335"
                d="M12 5c1.6 0 3 .6 4.1 1.6l3.1-3.1C17.3 1.7 14.8 1 12 1 7.4 1 3.5 3.6 1.6 7.4l3.7 2.8C6.2 7.2 8.9 5 12 5z"
              />
              <path
                fill="#4285F4"
                d="M23.5 12.3c0-.8-.1-1.6-.2-2.3H12v4.5h6.5c-.3 1.5-1.1 2.8-2.4 3.6l3.7 2.9c2.2-2 3.7-5 3.7-8.7z"
              />
              <path
                fill="#FBBC05"
                d="M5.3 14.8c-.2-.7-.4-1.5-.4-2.3s.2-1.6.4-2.3L1.6 7.4C.6 9.3 0 11.4 0 13.5c0 2.1.6 4.2 1.6 6.1l3.7-2.8z"
              />
              <path
                fill="#34A853"
                d="M12 24c3.2 0 6-1.1 8-3l-3.7-2.9c-1.1.7-2.5 1.2-4.3 1.2-3.1 0-5.8-2.1-6.7-5l-3.7 2.8C3.5 21.4 7.4 24 12 24z"
              />
            </svg>
            Continue with Google
          </a>
        ) : (
          <div className="text-center text-[11px] font-mono text-cf-dim px-3 py-2 rounded-lg bg-cf-deep border border-cf-border">
            Google Sign-In activates automatically once OAuth Client ID &amp; Secret are set in <code>.env</code>.
          </div>
        )}

        <p className="text-center text-xs text-cf-muted">
          New to ClipCat AI?{" "}
          <Link href="/signup" className="text-cf-accent hover:underline font-semibold">
            Create an account →
          </Link>
        </p>
      </Card>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-[60vh] flex items-center justify-center">
          <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
        </div>
      }
    >
      <LoginForm />
    </Suspense>
  );
}
