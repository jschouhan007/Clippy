"use client";

import React, { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Loader2, Lock, ShieldAlert, Sparkles } from "lucide-react";
import { useStudio } from "@/components/providers/StudioProvider";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

interface AuthGuardProps {
  children: React.ReactNode;
  requireAdmin?: boolean;
  requireSubscription?: boolean;
}

export const AuthGuard: React.FC<AuthGuardProps> = ({
  children,
  requireAdmin = false,
  requireSubscription = false,
}) => {
  const { user, authLoading } = useStudio();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.replace(`/login?next=${encodeURIComponent(pathname || "/studio")}`);
    }
  }, [authLoading, user, pathname, router]);

  if (authLoading || !user) {
    return (
      <div className="min-h-[65vh] flex items-center justify-center p-4">
        <Card className="p-6 flex items-center gap-3 text-sm text-cf-muted">
          <Loader2 className="w-5 h-5 animate-spin text-cf-accent" />
          <span>Verifying secure session...</span>
        </Card>
      </div>
    );
  }

  if (requireAdmin && !user.is_admin) {
    return (
      <div className="max-w-md mx-auto py-16">
        <Card className="p-7 text-center space-y-4 border-cf-error/40 bg-cf-error/5">
          <ShieldAlert className="w-10 h-10 text-cf-error mx-auto" />
          <h2 className="text-lg font-bold text-cf-text">Administrator Access Required</h2>
          <p className="text-xs text-cf-muted">
            Your account does not have administrator permissions to view this control center.
          </p>
          <Link href="/studio">
            <Button variant="secondary">Return to Studio</Button>
          </Link>
        </Card>
      </div>
    );
  }

  if (requireSubscription && !user.is_admin && !user.entitlement?.has_access) {
    return (
      <div className="max-w-lg mx-auto py-14">
        <Card className="p-7 text-center space-y-4 border-cf-accent/35 bg-cf-moss/40">
          <Lock className="w-10 h-10 text-cf-accent mx-auto" />
          <h2 className="text-xl font-bold text-cf-text">
            {user.entitlement?.status === "quota_exceeded"
              ? "Monthly Clip Quota Reached"
              : "Active Subscription Required"}
          </h2>
          <p className="text-sm text-cf-muted leading-relaxed">
            {user.entitlement?.status === "quota_exceeded"
              ? "You have used all clips in your current billing cycle. Upgrade your plan to keep creating Shorts."
              : "Subscribe to a ClipCat AI plan (or redeem an activation code) to upload videos, generate AI highlights, and export clips."}
          </p>
          <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
            <Link href="/plans">
              <Button size="lg">
                <Sparkles className="w-4 h-4" /> View Plans &amp; Unlock Tool
              </Button>
            </Link>
            <Link href="/">
              <Button variant="secondary">Back to Home</Button>
            </Link>
          </div>
        </Card>
      </div>
    );
  }

  return <>{children}</>;
};
