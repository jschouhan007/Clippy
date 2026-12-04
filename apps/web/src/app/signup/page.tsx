"use client";

import React, { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Loader2, Lock, Mail, User, ArrowRight, Sparkles, AlertCircle } from "lucide-react";
import { api } from "@/lib/api";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useStudio } from "@/components/providers/StudioProvider";

function SignupForm() {
  const router = useRouter();
  const params = useSearchParams();
  const planParam = params.get("plan");

  const { refreshAuth, googleOAuthEnabled, toast } = useStudio();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password.length < 8) {
      setErrorMsg("Password must be at least 8 characters.");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      await api.register({ email: email.trim(), password, full_name: fullName.trim() });
      await refreshAuth();
      toast.success("Account created! Choose a subscription plan to start clipping.");
      router.push(planParam ? `/plans?plan=${encodeURIComponent(planParam)}` : "/plans");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to create account");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="max-w-md mx-auto py-8 sm:py-12">
      <Card className="p-6 sm:p-7 space-y-5">
        <div className="space-y-1.5 text-center">
          <div className="w-10 h-10 rounded-xl bg-cf-moss border border-cf-accent/35 flex items-center justify-center mx-auto text-cf-accent">
            <Sparkles className="w-5 h-5" />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-cf-text">Create Your ClipCat AI Account</h1>
          <p className="text-xs text-cf-muted">
            Sign up to pick a subscription plan and turn long videos into viral Shorts.
          </p>
        </div>

        {errorMsg && (
          <div className="p-3 rounded-lg bg-cf-error/10 border border-cf-error/40 text-xs text-cf-error flex items-start gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="cf-label">Full Name</label>
            <div className="relative">
              <User className="w-4 h-4 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Alex Creator"
                className="cf-input pl-9 py-2.5 text-sm"
              />
            </div>
          </div>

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
            <label className="cf-label">Password (min 8 chars)</label>
            <div className="relative">
              <Lock className="w-4 h-4 text-cf-dim absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="password"
                required
                minLength={8}
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
                className="cf-input pl-9 py-2.5 text-sm"
              />
            </div>
          </div>

          <Button type="submit" disabled={submitting} size="lg" className="w-full">
            {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />}
            Create Account
          </Button>
        </form>

        <div className="relative flex py-1 items-center">
          <div className="flex-grow border-t border-cf-border" />
          <span className="shrink mx-3 text-[11px] font-mono uppercase text-cf-dim">or</span>
          <div className="flex-grow border-t border-cf-border" />
        </div>

        {googleOAuthEnabled ? (
          <a
            href={api.getGoogleAuthUrl(planParam ? `/plans?plan=${encodeURIComponent(planParam)}` : "/plans")}
            className="w-full inline-flex items-center justify-center gap-2.5 py-2.5 px-4 rounded-lg border border-cf-border bg-cf-panel hover:bg-cf-raised text-sm font-medium text-cf-text transition-colors"
          >
            Continue with Google
          </a>
        ) : (
          <div className="text-center text-[11px] font-mono text-cf-dim px-3 py-2 rounded-lg bg-cf-deep border border-cf-border">
            Google Sign-Up activates when OAuth Client ID &amp; Secret are set in <code>.env</code>.
          </div>
        )}

        <p className="text-center text-xs text-cf-muted">
          Already have an account?{" "}
          <Link href="/login" className="text-cf-accent hover:underline font-semibold">
            Sign in →
          </Link>
        </p>
      </Card>
    </div>
  );
}

export default function SignupPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-[60vh] flex items-center justify-center">
          <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
        </div>
      }
    >
      <SignupForm />
    </Suspense>
  );
}
