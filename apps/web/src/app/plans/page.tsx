"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Sparkles, KeyRound, Loader2, Shield, ArrowRight, Clock } from "lucide-react";
import { api } from "@/lib/api";
import { SubscriptionPlan } from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { AuthGuard } from "@/components/auth/AuthGuard";
import { useStudio } from "@/components/providers/StudioProvider";

function PlansContent() {
  const router = useRouter();
  const params = useSearchParams();
  const highlightedPlan = params.get("plan");
  const { user, refreshAuth, toast } = useStudio();

  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [instructions, setInstructions] = useState("");
  const [loading, setLoading] = useState(true);
  const [selectingId, setSelectingId] = useState<string | null>(null);
  const [promoCode, setPromoCode] = useState("");
  const [redeeming, setRedeeming] = useState(false);

  const loadData = async () => {
    setLoading(true);
    try {
      const [planList, subInfo] = await Promise.all([
        api.getPlans(),
        api.getMySubscription().catch(() => null),
      ]);
      setPlans(planList);
      if (subInfo) setInstructions(subInfo.payment_instructions || "");
    } catch {
      toast.error("Failed to load subscription plans");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleChoosePlan = async (planId: string) => {
    setSelectingId(planId);
    try {
      const res = await api.startCheckout(planId);
      if (res.checkout_url) {
        window.location.href = res.checkout_url;
        return;
      }
      await refreshAuth();
      toast.success(res.message);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not initiate plan selection");
    } finally {
      setSelectingId(null);
    }
  };

  const handleRedeem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!promoCode.trim()) return;
    setRedeeming(true);
    try {
      const res = await api.redeemPromoCode(promoCode.trim());
      await refreshAuth();
      toast.success(res.message);
      setPromoCode("");
      router.push("/studio");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Invalid activation code");
    } finally {
      setRedeeming(false);
    }
  };

  return (
    <div className="space-y-8 max-w-5xl mx-auto py-2">
      <div className="space-y-2 text-center">
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-cf-text">
          ClipCat AI Subscription Plans
        </h1>
        <p className="text-sm text-cf-muted max-w-2xl mx-auto">
          {instructions ||
            "Select a plan to unlock AI video clipping, face tracking, and multi-platform exports."}
        </p>
      </div>

      {user?.is_admin && (
        <Card className="p-4 border-cf-accent/40 bg-cf-moss/55 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2.5 text-sm text-cf-text">
            <Shield className="w-5 h-5 text-cf-accent" />
            <span>
              <strong>Admin Unlimited Account:</strong> You already have unlimited access to all tools.
            </span>
          </div>
          <Link href="/admin">
            <Button size="sm">Open Admin Dashboard</Button>
          </Link>
        </Card>
      )}

      {user && !user.is_admin && user.entitlement?.status === "pending_payment" && (
        <Card className="p-4 border-cf-warn/45 bg-cf-warn/10 flex items-center gap-3 text-sm text-cf-text">
          <Clock className="w-5 h-5 text-cf-warn shrink-0" />
          <div>
            <strong>Pending Activation:</strong> Your request for plan{" "}
            <span className="font-mono text-cf-accent">{user.entitlement.plan_id}</span> is awaiting admin confirmation, or redeem an activation code below to unlock immediately.
          </div>
        </Card>
      )}

      {loading ? (
        <div className="flex justify-center py-12">
          <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {plans.map((plan) => {
            const isCurrent = user?.entitlement?.has_access && user.entitlement.plan_id === plan.id;
            const isHighlighted = highlightedPlan === plan.id || plan.id === "pro";
            return (
              <Card
                key={plan.id}
                className={`p-6 flex flex-col justify-between gap-6 ${
                  isHighlighted ? "border-cf-accent/60 bg-cf-moss/40 shadow-xl" : ""
                }`}
              >
                <div className="space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-lg font-bold text-cf-text">{plan.name}</h2>
                    {isCurrent && (
                      <span className="cf-badge-mono bg-cf-moss text-cf-accent border-cf-accent/35">
                        Current Plan
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-cf-muted">{plan.tagline}</p>
                  <div className="flex items-baseline gap-1">
                    <span className="text-3xl font-extrabold font-mono text-cf-text">
                      ${(plan.price_monthly_cents / 100).toFixed(0)}
                    </span>
                    <span className="text-xs font-mono text-cf-dim">/ month</span>
                  </div>
                  <ul className="space-y-2 pt-2 border-t border-cf-border/70">
                    {plan.features.map((f) => (
                      <li key={f} className="flex items-start gap-2 text-xs text-cf-text">
                        <Check className="w-3.5 h-3.5 text-cf-accent shrink-0 mt-0.5" />
                        <span>{f}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <Button
                  size="lg"
                  className="w-full"
                  variant={isHighlighted ? "primary" : "secondary"}
                  disabled={selectingId === plan.id || Boolean(isCurrent) || Boolean(user?.is_admin)}
                  onClick={() => handleChoosePlan(plan.id)}
                >
                  {selectingId === plan.id ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <Sparkles className="w-4 h-4" />
                  )}
                  {isCurrent ? "Active Plan" : `Choose ${plan.name}`}
                </Button>
              </Card>
            );
          })}
        </div>
      )}

      {/* Activation / Promo Code Redemption */}
      <Card className="p-5 sm:p-6 space-y-3 border-cf-border bg-cf-panel">
        <div className="flex items-center gap-2 text-sm font-bold text-cf-text">
          <KeyRound className="w-4 h-4 text-cf-accent" />
          Redeem Activation or Promo Code
        </div>
        <p className="text-xs text-cf-muted">
          Have an activation code issued by ClipCat AI Admin? Enter it below for instant access.
        </p>
        <form onSubmit={handleRedeem} className="flex flex-col sm:flex-row gap-2.5">
          <input
            type="text"
            value={promoCode}
            onChange={(e) => setPromoCode(e.target.value.toUpperCase())}
            placeholder="e.g. CAT-A1B2-C3D4"
            className="cf-input flex-1 font-mono text-sm uppercase"
          />
          <Button type="submit" disabled={redeeming || !promoCode.trim()}>
            {redeeming ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4" />}
            Activate Access
          </Button>
        </form>
      </Card>
    </div>
  );
}

export default function PlansPage() {
  return (
    <AuthGuard>
      <Suspense
        fallback={
          <div className="flex justify-center py-12">
            <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
          </div>
        }
      >
        <PlansContent />
      </Suspense>
    </AuthGuard>
  );
}
