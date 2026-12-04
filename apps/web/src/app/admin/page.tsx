"use client";

import React, { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  Shield,
  Users,
  Video,
  Settings as SettingsIcon,
  Plus,
  Trash2,
  Loader2,
  CheckCircle2,
  Ban,
  KeyRound,
  Copy,
  Check,
  Sparkles,
  UploadCloud,
  Film,
  Eye,
  EyeOff,
  Save,
} from "lucide-react";
import { api } from "@/lib/api";
import {
  AdminAccountItem,
  AdminOverview,
  AdminRenderItem,
  AdminUserRow,
  LandingClip,
  PromoCodeItem,
  SiteSettings,
  SubscriptionPlan,
} from "@/types";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { AuthGuard } from "@/components/auth/AuthGuard";
import { useStudio } from "@/components/providers/StudioProvider";

type AdminTab = "overview" | "showcase" | "users" | "site";

function AdminDashboardContent() {
  const { toast } = useStudio();
  const params = useSearchParams();
  const initialTab = (params.get("tab") as AdminTab) || "overview";

  const [activeTab, setActiveTab] = useState<AdminTab>(
    ["overview", "showcase", "users", "site"].includes(initialTab) ? initialTab : "overview"
  );
  const [loading, setLoading] = useState(true);

  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [plans, setPlans] = useState<SubscriptionPlan[]>([]);
  const [showcase, setShowcase] = useState<LandingClip[]>([]);
  const [renders, setRenders] = useState<AdminRenderItem[]>([]);
  const [promos, setPromos] = useState<PromoCodeItem[]>([]);
  const [site, setSite] = useState<SiteSettings | null>(null);
  const [adminAccounts, setAdminAccounts] = useState<AdminAccountItem[]>([]);
  const [newAdminEmail, setNewAdminEmail] = useState("");
  const [newAdminNotes, setNewAdminNotes] = useState("");
  const [addingAdminEmail, setAddingAdminEmail] = useState(false);

  // User filter & grant controls
  const [userSearch, setUserSearch] = useState("");
  const [userFilter, setUserFilter] = useState<"all" | "active_sub" | "pending" | "none" | "suspended">("all");
  const [grantPlanByUser, setGrantPlanByUser] = useState<Record<string, string>>({});
  const [grantDaysByUser, setGrantDaysByUser] = useState<Record<string, number>>({});

  // Add from rendered clip form
  const [selectedRenderKey, setSelectedRenderKey] = useState("");
  const [renderClipTitle, setRenderClipTitle] = useState("");
  const [renderClipDesc, setRenderClipDesc] = useState("");
  const [renderClipCategory, setRenderClipCategory] = useState("Viral Shorts");
  const [renderClipViews, setRenderClipViews] = useState("Cut with ClipCat AI");
  const [addingShowcase, setAddingShowcase] = useState(false);

  // Direct showcase upload form
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadDesc, setUploadDesc] = useState("");
  const [uploadAspect, setUploadAspect] = useState("9:16");
  const [uploadingClip, setUploadingClip] = useState(false);

  // Promo code creation
  const [promoPlanId, setPromoPlanId] = useState("pro");
  const [promoDays, setPromoDays] = useState(30);
  const [promoUses, setPromoUses] = useState(1);
  const [promoCustom, setPromoCustom] = useState("");
  const [createdPlainCode, setCreatedPlainCode] = useState<string | null>(null);
  const [copiedCode, setCopiedCode] = useState(false);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [ov, us, aa, pl, sc, rn, pr, st] = await Promise.all([
        api.adminGetOverview(),
        api.adminListUsers(),
        api.adminListAdminAccounts(),
        api.adminListPlans(),
        api.adminListShowcase(),
        api.adminListRenders(),
        api.adminListPromoCodes(),
        api.adminGetSiteSettings(),
      ]);
      setOverview(ov);
      setUsers(us);
      setAdminAccounts(aa);
      setPlans(pl);
      setShowcase(sc);
      setRenders(rn);
      setPromos(pr);
      setSite(st);
      if (rn.length > 0 && !selectedRenderKey) {
        setSelectedRenderKey(`${rn[0].job_id}:${rn[0].clip_index}`);
        setRenderClipTitle(`${rn[0].project_name} — Clip #${rn[0].clip_index + 1}`);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to load Admin Dashboard");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleGrantSub = async (userId: string) => {
    const plan_id = grantPlanByUser[userId] || "pro";
    const duration_days = grantDaysByUser[userId] || 30;
    try {
      const updated = await api.adminManageSubscription(userId, {
        action: "activate",
        plan_id,
        duration_days,
      });
      setUsers((prev) => prev.map((u) => (u.id === userId ? updated : u)));
      toast.success(`Activated ${plan_id} (${duration_days}d) for ${updated.email}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to activate subscription");
    }
  };

  const handleRevokeSub = async (userId: string) => {
    try {
      const updated = await api.adminManageSubscription(userId, { action: "revoke" });
      setUsers((prev) => prev.map((u) => (u.id === userId ? updated : u)));
      toast.info(`Revoked subscription for ${updated.email}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to revoke subscription");
    }
  };

  const handleToggleActive = async (u: AdminUserRow) => {
    try {
      const updated = await api.adminUpdateUser(u.id, { is_active: !u.is_active });
      setUsers((prev) => prev.map((row) => (row.id === u.id ? updated : row)));
      toast.info(`${updated.email} is now ${updated.is_active ? "active" : "suspended"}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to update account status");
    }
  };

  const handleAddAdminAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    const email = newAdminEmail.trim().toLowerCase();
    if (!email) return;
    setAddingAdminEmail(true);
    try {
      const created = await api.adminAddAdminAccount({
        email,
        notes: newAdminNotes.trim(),
      });
      setAdminAccounts((prev) => {
        const filtered = prev.filter((item) => item.email !== created.email);
        return [...filtered, created];
      });
      setNewAdminEmail("");
      setNewAdminNotes("");
      const updatedUsers = await api.adminListUsers();
      setUsers(updatedUsers);
      toast.success(`${created.email} is now a persistent Google Admin account!`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to add Google Admin");
    } finally {
      setAddingAdminEmail(false);
    }
  };

  const handleRemoveAdminAccount = async (item: AdminAccountItem) => {
    if (item.is_protected) return;
    if (!confirm(`Remove Admin privileges from ${item.email}?`)) return;
    try {
      await api.adminRemoveAdminAccount(item.email);
      setAdminAccounts((prev) => prev.filter((a) => a.email !== item.email));
      const updatedUsers = await api.adminListUsers();
      setUsers(updatedUsers);
      toast.info(`Removed admin access for ${item.email}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Cannot remove protected admin account");
    }
  };

  const handleResetUserPassword = async (u: AdminUserRow) => {
    const nextPw = prompt(`Enter new password (min 8 chars) for ${u.email}:`);
    if (!nextPw || nextPw.length < 8) {
      if (nextPw !== null) toast.error("Password must be at least 8 characters");
      return;
    }
    try {
      await api.adminUpdateUser(u.id, { new_password: nextPw });
      toast.success(`Password updated & sessions rotated for ${u.email}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Password update failed");
    }
  };

  const handleAddFromRender = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedRenderKey || !renderClipTitle.trim()) return;
    const [job_id, idxStr] = selectedRenderKey.split(":");
    setAddingShowcase(true);
    try {
      const created = await api.adminAddShowcaseFromRender({
        job_id,
        clip_index: parseInt(idxStr, 10) || 0,
        title: renderClipTitle.trim(),
        description: renderClipDesc.trim(),
        category: renderClipCategory.trim() || "Viral Shorts",
        views_label: renderClipViews.trim() || "Cut with ClipCat AI",
        is_featured: true,
        is_published: true,
        sort_order: showcase.length,
      });
      setShowcase((prev) => [...prev, created]);
      setRenderClipTitle("");
      setRenderClipDesc("");
      toast.success("Clip published to Landing Page!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to promote clip");
    } finally {
      setAddingShowcase(false);
    }
  };

  const handleUploadShowcase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile || !uploadTitle.trim()) return;
    setUploadingClip(true);
    try {
      const fd = new FormData();
      fd.append("file", uploadFile);
      fd.append("title", uploadTitle.trim());
      fd.append("description", uploadDesc.trim());
      fd.append("aspect_ratio", uploadAspect);
      fd.append("category", "Featured Showcase");
      fd.append("is_featured", "true");
      fd.append("is_published", "true");
      fd.append("sort_order", String(showcase.length));
      const created = await api.adminUploadShowcase(fd);
      setShowcase((prev) => [...prev, created]);
      setUploadFile(null);
      setUploadTitle("");
      setUploadDesc("");
      toast.success("Uploaded showcase clip to Landing Page!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Showcase upload failed");
    } finally {
      setUploadingClip(false);
    }
  };

  const handleEditShowcaseMeta = async (clip: LandingClip, updates: Partial<LandingClip>) => {
    try {
      const updated = await api.adminUpdateShowcase(clip.id, updates);
      setShowcase((prev) => prev.map((c) => (c.id === clip.id ? updated : c)));
      toast.success("Showcase clip updated");
    } catch {
      toast.error("Failed to update showcase clip");
    }
  };

  const handleDeleteShowcase = async (clip: LandingClip) => {
    if (!confirm(`Delete showcase clip "${clip.title}" from the landing page?`)) return;
    try {
      await api.adminDeleteShowcase(clip.id);
      setShowcase((prev) => prev.filter((c) => c.id !== clip.id));
      toast.info("Showcase clip removed");
    } catch {
      toast.error("Failed to remove showcase clip");
    }
  };

  const handleSaveSiteSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!site) return;
    try {
      const saved = await api.adminUpdateSiteSettings(site);
      setSite(saved);
      toast.success("Landing page & website settings saved!");
    } catch {
      toast.error("Failed to save website settings");
    }
  };

  const handleSavePlan = async (plan: SubscriptionPlan) => {
    try {
      const updated = await api.adminUpdatePlan(plan.id, plan);
      setPlans((prev) => prev.map((p) => (p.id === plan.id ? updated : p)));
      toast.success(`Updated plan "${updated.name}"`);
    } catch {
      toast.error("Failed to update plan");
    }
  };

  const handleCreatePromo = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const created = await api.adminCreatePromoCode({
        plan_id: promoPlanId,
        duration_days: promoDays,
        max_uses: promoUses,
        custom_code: promoCustom.trim() || undefined,
      });
      setCreatedPlainCode(created.code || null);
      setPromoCustom("");
      setPromos((prev) => [created, ...prev]);
      toast.success("Activation code generated!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to create code");
    }
  };

  const handleDeletePromo = async (id: string) => {
    try {
      await api.adminDeletePromoCode(id);
      setPromos((prev) => prev.filter((p) => p.id !== id));
      toast.info("Promo code revoked");
    } catch {
      toast.error("Failed to revoke promo code");
    }
  };

  const filteredUsers = users.filter((u) => {
    const q = userSearch.trim().toLowerCase();
    if (q && !u.email.toLowerCase().includes(q) && !u.full_name.toLowerCase().includes(q)) {
      return false;
    }
    if (userFilter === "active_sub") return u.subscription?.status === "active";
    if (userFilter === "pending") return u.subscription?.status === "pending_payment";
    if (userFilter === "none") return !u.is_admin && (!u.subscription || !["active", "pending_payment"].includes(u.subscription.status));
    if (userFilter === "suspended") return !u.is_active;
    return true;
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-cf-border">
        <div>
          <div className="flex items-center gap-2 text-xs font-mono text-cf-accent uppercase tracking-wider">
            <Shield className="w-3.5 h-3.5" /> Administrator Command Center
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-cf-text mt-1">
            ClipCat AI Platform Management
          </h1>
          <p className="text-xs text-cf-muted mt-0.5">
            Manage landing page clips, user accounts, active subscriptions, plan pricing &amp; promo codes.
          </p>
        </div>

        <div className="flex flex-wrap gap-1 p-1 rounded-xl bg-cf-panel border border-cf-border">
          {(
            [
              { id: "overview", label: "Overview", icon: Sparkles },
              { id: "showcase", label: "Landing Clips", icon: Film },
              { id: "users", label: "Users & Subscriptions", icon: Users },
              { id: "site", label: "Site, Plans & Codes", icon: SettingsIcon },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                  active
                    ? "bg-cf-raised text-cf-accent border-cf-accent/35 font-semibold"
                    : "border-transparent text-cf-muted hover:text-cf-text"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {loading ? (
        <div className="flex justify-center py-20">
          <Loader2 className="w-7 h-7 animate-spin text-cf-accent" />
        </div>
      ) : (
        <>
          {/* TAB 1: OVERVIEW */}
          {activeTab === "overview" && overview && (
            <div className="space-y-6">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
                {[
                  { label: "Total Users", value: overview.total_users, sub: `${overview.active_users} active` },
                  { label: "Active Subscriptions", value: overview.active_subscriptions, sub: `${overview.pending_subscriptions} pending approval` },
                  { label: "Projects / Renders", value: `${overview.total_projects} / ${overview.completed_render_jobs}`, sub: `Encoder: ${overview.hw_encoder}` },
                  { label: "Landing Showcase", value: overview.showcase_clips, sub: overview.google_oauth_enabled ? "Google OAuth ON" : "Google OAuth Unconfigured" },
                ].map((kpi) => (
                  <Card key={kpi.label} className="p-4 space-y-1">
                    <div className="text-xs text-cf-muted">{kpi.label}</div>
                    <div className="text-2xl font-bold font-mono text-cf-text">{kpi.value}</div>
                    <div className="text-[11px] font-mono text-cf-accent">{kpi.sub}</div>
                  </Card>
                ))}
              </div>

              <Card className="p-5 space-y-3">
                <h2 className="text-sm font-bold text-cf-text">Local Tooling &amp; Integrations Status</h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5 text-xs font-mono">
                  {overview.tools.map((t) => (
                    <div key={t.name} className="px-3 py-2 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between">
                      <span className="text-cf-text">{t.name}</span>
                      <span className={t.present ? "text-cf-accent" : "text-cf-warn"}>
                        {t.present ? "Ready" : "Missing"}
                      </span>
                    </div>
                  ))}
                  <div className="px-3 py-2 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between">
                    <span className="text-cf-text">Google OAuth</span>
                    <span className={overview.google_oauth_enabled ? "text-cf-accent" : "text-cf-dim"}>
                      {overview.google_oauth_enabled ? "Configured" : "Not Set"}
                    </span>
                  </div>
                  <div className="px-3 py-2 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between">
                    <span className="text-cf-text">Stripe Billing</span>
                    <span className={overview.stripe_enabled ? "text-cf-accent" : "text-cf-dim"}>
                      {overview.stripe_enabled ? "Configured" : "Manual / Codes"}
                    </span>
                  </div>
                </div>
              </Card>
            </div>
          )}

          {/* TAB 2: LANDING SHOWCASE MANAGER */}
          {activeTab === "showcase" && (
            <div className="space-y-6">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                {/* Promote clip rendered by ClipCat AI */}
                <Card className="p-5 space-y-4">
                  <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
                    <Sparkles className="w-4 h-4 text-cf-accent" />
                    Add Clip Cut With ClipCat AI to Landing Page
                  </h2>
                  {renders.length === 0 ? (
                    <p className="text-xs text-cf-muted">
                      No completed render exports found yet. Cut a clip in Creator Studio first, or upload a clip directly on the right.
                    </p>
                  ) : (
                    <form onSubmit={handleAddFromRender} className="space-y-3">
                      <div>
                        <label className="cf-label">Select Rendered Export</label>
                        <select
                          value={selectedRenderKey}
                          onChange={(e) => {
                            setSelectedRenderKey(e.target.value);
                            const match = renders.find((r) => `${r.job_id}:${r.clip_index}` === e.target.value);
                            if (match) setRenderClipTitle(`${match.project_name} — Clip #${match.clip_index + 1}`);
                          }}
                          className="cf-select text-xs font-mono"
                        >
                          {renders.map((r) => (
                            <option key={`${r.job_id}:${r.clip_index}`} value={`${r.job_id}:${r.clip_index}`}>
                              {r.project_name} · #{r.clip_index + 1} ({r.filename})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="grid grid-cols-2 gap-2.5">
                        <div>
                          <label className="cf-label">Showcase Title</label>
                          <input
                            type="text"
                            required
                            value={renderClipTitle}
                            onChange={(e) => setRenderClipTitle(e.target.value)}
                            className="cf-input text-xs"
                          />
                        </div>
                        <div>
                          <label className="cf-label">Category</label>
                          <input
                            type="text"
                            value={renderClipCategory}
                            onChange={(e) => setRenderClipCategory(e.target.value)}
                            className="cf-input text-xs"
                          />
                        </div>
                      </div>
                      <div className="grid grid-cols-2 gap-2.5">
                        <div>
                          <label className="cf-label">Badge Label</label>
                          <input
                            type="text"
                            value={renderClipViews}
                            onChange={(e) => setRenderClipViews(e.target.value)}
                            className="cf-input text-xs"
                          />
                        </div>
                        <div>
                          <label className="cf-label">Description</label>
                          <input
                            type="text"
                            value={renderClipDesc}
                            onChange={(e) => setRenderClipDesc(e.target.value)}
                            placeholder="e.g. Hormozi Pop captions · 9:16"
                            className="cf-input text-xs"
                          />
                        </div>
                      </div>
                      <Button type="submit" disabled={addingShowcase} className="w-full">
                        {addingShowcase ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />}
                        Feature on Public Landing Page
                      </Button>
                    </form>
                  )}
                </Card>

                {/* Direct Showcase Upload */}
                <Card className="p-5 space-y-4">
                  <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
                    <UploadCloud className="w-4 h-4 text-cf-accent" />
                    Upload Showcase Video Directly
                  </h2>
                  <form onSubmit={handleUploadShowcase} className="space-y-3">
                    <div>
                      <label className="cf-label">Video File (.mp4 / .webm / .mov)</label>
                      <input
                        type="file"
                        required
                        accept="video/*"
                        onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                        className="cf-input text-xs py-1.5"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2.5">
                      <div>
                        <label className="cf-label">Title</label>
                        <input
                          type="text"
                          required
                          value={uploadTitle}
                          onChange={(e) => setUploadTitle(e.target.value)}
                          placeholder="Podcast Hook Example"
                          className="cf-input text-xs"
                        />
                      </div>
                      <div>
                        <label className="cf-label">Aspect Ratio</label>
                        <select
                          value={uploadAspect}
                          onChange={(e) => setUploadAspect(e.target.value)}
                          className="cf-select text-xs"
                        >
                          <option value="9:16">9:16 Vertical</option>
                          <option value="1:1">1:1 Square</option>
                          <option value="16:9">16:9 Landscape</option>
                        </select>
                      </div>
                    </div>
                    <div>
                      <label className="cf-label">Caption / Note</label>
                      <input
                        type="text"
                        value={uploadDesc}
                        onChange={(e) => setUploadDesc(e.target.value)}
                        placeholder="Active speaker tracking + kinetic captions"
                        className="cf-input text-xs"
                      />
                    </div>
                    <Button type="submit" disabled={uploadingClip || !uploadFile} variant="secondary" className="w-full">
                      {uploadingClip ? <Loader2 className="w-4 h-4 animate-spin" /> : <UploadCloud className="w-4 h-4" />}
                      Upload Showcase Clip
                    </Button>
                  </form>
                </Card>
              </div>

              {/* Manage existing landing clips */}
              <div className="space-y-3">
                <h3 className="text-sm font-bold text-cf-text">
                  Published &amp; Draft Landing Clips ({showcase.length})
                </h3>
                {showcase.length === 0 ? (
                  <Card className="p-8 text-center text-xs text-cf-muted">No showcase clips yet.</Card>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                    {showcase.map((clip) => (
                      <Card key={clip.id} className="overflow-hidden flex flex-col">
                        <div className="bg-black aspect-[9/16] max-h-[260px] flex items-center justify-center border-b border-cf-border">
                          <video src={clip.video_url} controls playsInline preload="metadata" className="w-full h-full object-contain" />
                        </div>
                        <div className="p-3.5 space-y-2.5 text-xs">
                          <input
                            type="text"
                            defaultValue={clip.title}
                            onBlur={(e) => {
                              if (e.target.value.trim() && e.target.value.trim() !== clip.title) {
                                handleEditShowcaseMeta(clip, { title: e.target.value.trim() });
                              }
                            }}
                            className="cf-input text-xs font-semibold"
                          />
                          <div className="grid grid-cols-2 gap-2">
                            <input
                              type="text"
                              defaultValue={clip.category}
                              onBlur={(e) => {
                                if (e.target.value.trim() !== clip.category) {
                                  handleEditShowcaseMeta(clip, { category: e.target.value.trim() });
                                }
                              }}
                              className="cf-input text-[11px]"
                              title="Category"
                            />
                            <input
                              type="text"
                              defaultValue={clip.views_label}
                              onBlur={(e) => {
                                if (e.target.value.trim() !== clip.views_label) {
                                  handleEditShowcaseMeta(clip, { views_label: e.target.value.trim() });
                                }
                              }}
                              className="cf-input text-[11px]"
                              title="Badge / Views Label"
                            />
                          </div>
                          <div className="flex items-center justify-between pt-1 border-t border-cf-border/60">
                            <button
                              type="button"
                              onClick={() => handleEditShowcaseMeta(clip, { is_published: !clip.is_published })}
                              className={`inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] font-mono border ${
                                clip.is_published
                                  ? "bg-cf-moss text-cf-accent border-cf-accent/35"
                                  : "bg-cf-deep text-cf-dim border-cf-border"
                              }`}
                            >
                              {clip.is_published ? <Eye className="w-3 h-3" /> : <EyeOff className="w-3 h-3" />}
                              {clip.is_published ? "Published" : "Hidden"}
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteShowcase(clip)}
                              className="p-1.5 rounded text-cf-dim hover:text-cf-error hover:bg-cf-error/10 transition-colors"
                              aria-label={`Delete ${clip.title}`}
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </Card>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* TAB 3: USERS & SUBSCRIPTIONS */}
          {activeTab === "users" && (
            <div className="space-y-5">
              {/* Persistent Google Admin Allowlist Card */}
              <Card className="p-5 space-y-4 border-cf-accent/30">
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
                      <Shield className="w-4 h-4 text-cf-accent" />
                      Google Admin Accounts (Persistent &amp; Protected)
                    </h2>
                    <p className="text-xs text-cf-muted mt-0.5">
                      Listed Google accounts automatically sign into the Admin Dashboard with unlimited tool access and persist in the database. Core owner accounts cannot be deleted.
                    </p>
                  </div>
                </div>

                <form onSubmit={handleAddAdminAccount} className="grid grid-cols-1 md:grid-cols-12 gap-2.5">
                  <input
                    type="email"
                    required
                    value={newAdminEmail}
                    onChange={(e) => setNewAdminEmail(e.target.value)}
                    placeholder="Add Google email for Admin access (e.g. yourname@gmail.com)"
                    className="cf-input text-xs md:col-span-6"
                  />
                  <input
                    type="text"
                    value={newAdminNotes}
                    onChange={(e) => setNewAdminNotes(e.target.value)}
                    placeholder="Label / Note (optional)"
                    className="cf-input text-xs md:col-span-3"
                  />
                  <Button type="submit" disabled={addingAdminEmail} className="md:col-span-3">
                    {addingAdminEmail ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
                    Add Google Admin
                  </Button>
                </form>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                  {adminAccounts.map((acc) => (
                    <div
                      key={acc.email}
                      className="p-3 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-xs font-bold text-cf-text truncate">
                            {acc.email}
                          </span>
                          {acc.is_protected && (
                            <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/35">
                              PERMANENT OWNER
                            </span>
                          )}
                          <span
                            className={`cf-badge-mono text-[10px] ${
                              acc.has_signed_in
                                ? "bg-cf-moss/60 text-cf-text border-cf-accent/25"
                                : "bg-cf-panel text-cf-dim border-cf-border"
                            }`}
                          >
                            {acc.has_signed_in ? "Google Verified" : "Ready for Google Sign-In"}
                          </span>
                        </div>
                        <div className="text-[11px] text-cf-muted truncate">
                          {acc.notes || acc.full_name || "Admin Access"} · Added by {acc.added_by}
                        </div>
                      </div>

                      {acc.is_protected ? (
                        <span className="text-[10px] font-mono text-cf-accent shrink-0 px-2 py-1 rounded bg-cf-moss/40 border border-cf-accent/20">
                          Locked
                        </span>
                      ) : (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => handleRemoveAdminAccount(acc)}
                          className="shrink-0"
                        >
                          <Trash2 className="w-3 h-3" /> Remove
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              </Card>

              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <input
                  type="text"
                  value={userSearch}
                  onChange={(e) => setUserSearch(e.target.value)}
                  placeholder="Search user email or name..."
                  className="cf-input max-w-sm text-xs"
                />
                <div className="flex flex-wrap gap-1 p-1 rounded-lg bg-cf-panel border border-cf-border">
                  {(
                    [
                      { id: "all", label: "All" },
                      { id: "active_sub", label: "Active Sub" },
                      { id: "pending", label: "Pending" },
                      { id: "none", label: "Free / No Plan" },
                      { id: "suspended", label: "Suspended" },
                    ] as const
                  ).map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => setUserFilter(f.id)}
                      className={`px-2.5 py-1 rounded text-xs font-medium ${
                        userFilter === f.id
                          ? "bg-cf-raised text-cf-accent font-semibold"
                          : "text-cf-muted hover:text-cf-text"
                      }`}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-3">
                {filteredUsers.map((u) => (
                  <Card key={u.id} className="p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-bold text-sm text-cf-text">{u.email}</span>
                        <span className="cf-badge-mono text-[10px] bg-cf-deep border-cf-border text-cf-muted uppercase">
                          {u.auth_provider}
                        </span>
                        {u.is_admin && (
                          <span className="cf-badge-mono text-[10px] bg-cf-moss text-cf-accent border-cf-accent/35">
                            ADMIN UNLIMITED
                          </span>
                        )}
                        {!u.is_active && (
                          <span className="cf-badge-mono text-[10px] bg-cf-error/15 text-cf-error border-cf-error/35">
                            SUSPENDED
                          </span>
                        )}
                        {u.subscription && (
                          <span
                            className={`cf-badge-mono text-[10px] ${
                              u.subscription.status === "active"
                                ? "bg-cf-moss text-cf-accent border-cf-accent/35"
                                : u.subscription.status === "pending_payment"
                                ? "bg-cf-warn/15 text-cf-warn border-cf-warn/35"
                                : "bg-cf-deep text-cf-dim border-cf-border"
                            }`}
                          >
                            {u.subscription.plan_name} · {u.subscription.status}
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-cf-muted">
                        {u.full_name || "No name"} · Projects: <strong>{u.project_count}</strong>
                        {u.subscription
                          ? ` · Usage: ${u.subscription.clips_used}/${
                              u.subscription.clips_limit < 0 ? "∞" : u.subscription.clips_limit
                            } clips`
                          : " · No subscription"}
                      </div>
                    </div>

                    {!u.is_admin && (
                      <div className="flex flex-wrap items-center gap-2 shrink-0">
                        <select
                          value={grantPlanByUser[u.id] || u.subscription?.plan_id || "pro"}
                          onChange={(e) => setGrantPlanByUser((p) => ({ ...p, [u.id]: e.target.value }))}
                          className="cf-select text-xs py-1 w-32"
                        >
                          {plans.map((pl) => (
                            <option key={pl.id} value={pl.id}>
                              {pl.name}
                            </option>
                          ))}
                        </select>
                        <select
                          value={grantDaysByUser[u.id] || 30}
                          onChange={(e) =>
                            setGrantDaysByUser((p) => ({ ...p, [u.id]: parseInt(e.target.value, 10) }))
                          }
                          className="cf-select text-xs py-1 w-24"
                        >
                          <option value={30}>30 days</option>
                          <option value={90}>90 days</option>
                          <option value={365}>1 year</option>
                        </select>
                        <Button size="sm" onClick={() => handleGrantSub(u.id)}>
                          <CheckCircle2 className="w-3.5 h-3.5" /> Activate
                        </Button>
                        {u.subscription?.status === "active" && (
                          <Button size="sm" variant="secondary" onClick={() => handleRevokeSub(u.id)}>
                            Revoke Sub
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant={u.is_active ? "danger" : "secondary"}
                          onClick={() => handleToggleActive(u)}
                        >
                          <Ban className="w-3.5 h-3.5" />
                          {u.is_active ? "Suspend" : "Unsuspend"}
                        </Button>
                        <Button size="sm" variant="ghost" onClick={() => handleResetUserPassword(u)}>
                          Reset PW
                        </Button>
                      </div>
                    )}
                  </Card>
                ))}
              </div>
            </div>
          )}

          {/* TAB 4: WEBSITE, PLANS & PROMO CODES */}
          {activeTab === "site" && (
            <div className="space-y-6">
              {site && (
                <Card className="p-5 space-y-4">
                  <h2 className="text-sm font-bold text-cf-text">Landing Page &amp; Registration Controls</h2>
                  <form onSubmit={handleSaveSiteSettings} className="space-y-3">
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div>
                        <label className="cf-label">Hero Badge</label>
                        <input
                          type="text"
                          value={site.hero_badge}
                          onChange={(e) => setSite({ ...site, hero_badge: e.target.value })}
                          className="cf-input text-xs"
                        />
                      </div>
                      <div>
                        <label className="cf-label">Primary CTA Button Text</label>
                        <input
                          type="text"
                          value={site.cta_primary_text}
                          onChange={(e) => setSite({ ...site, cta_primary_text: e.target.value })}
                          className="cf-input text-xs"
                        />
                      </div>
                    </div>
                    <div>
                      <label className="cf-label">Hero Headline</label>
                      <input
                        type="text"
                        value={site.hero_title}
                        onChange={(e) => setSite({ ...site, hero_title: e.target.value })}
                        className="cf-input text-sm font-semibold"
                      />
                    </div>
                    <div>
                      <label className="cf-label">Hero Subtitle</label>
                      <textarea
                        rows={2}
                        value={site.hero_subtitle}
                        onChange={(e) => setSite({ ...site, hero_subtitle: e.target.value })}
                        className="cf-input text-xs"
                      />
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div>
                        <label className="cf-label">Payment / Upgrade Instructions</label>
                        <input
                          type="text"
                          value={site.payment_instructions}
                          onChange={(e) => setSite({ ...site, payment_instructions: e.target.value })}
                          className="cf-input text-xs"
                        />
                      </div>
                      <div>
                        <label className="cf-label">Support Email</label>
                        <input
                          type="text"
                          value={site.support_email}
                          onChange={(e) => setSite({ ...site, support_email: e.target.value })}
                          className="cf-input text-xs"
                        />
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-5 pt-1">
                      <label className="inline-flex items-center gap-2 text-xs text-cf-text cursor-pointer">
                        <input
                          type="checkbox"
                          checked={site.allow_signups}
                          onChange={(e) => setSite({ ...site, allow_signups: e.target.checked })}
                        />
                        Allow New User Signups
                      </label>
                      <label className="inline-flex items-center gap-2 text-xs text-cf-text cursor-pointer">
                        <input
                          type="checkbox"
                          checked={site.maintenance_mode}
                          onChange={(e) => setSite({ ...site, maintenance_mode: e.target.checked })}
                        />
                        Maintenance Notice
                      </label>
                      <Button type="submit" size="sm">
                        <Save className="w-3.5 h-3.5" /> Save Website Config
                      </Button>
                    </div>
                  </form>
                </Card>
              )}

              {/* Subscription Plans Configuration */}
              <Card className="p-5 space-y-4">
                <h2 className="text-sm font-bold text-cf-text">Subscription Plan Pricing &amp; Quotas</h2>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {plans.map((pl) => (
                    <div key={pl.id} className="p-4 rounded-xl bg-cf-deep border border-cf-border space-y-2.5 text-xs">
                      <div className="font-mono text-[10px] uppercase text-cf-accent">{pl.id}</div>
                      <input
                        type="text"
                        value={pl.name}
                        onChange={(e) =>
                          setPlans((prev) => prev.map((x) => (x.id === pl.id ? { ...x, name: e.target.value } : x)))
                        }
                        className="cf-input text-xs font-bold"
                      />
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <label className="cf-label">Price ($/mo)</label>
                          <input
                            type="number"
                            value={Math.round(pl.price_monthly_cents / 100)}
                            onChange={(e) =>
                              setPlans((prev) =>
                                prev.map((x) =>
                                  x.id === pl.id
                                    ? { ...x, price_monthly_cents: Math.max(0, (parseInt(e.target.value, 10) || 0) * 100) }
                                    : x
                                )
                              )
                            }
                            className="cf-input text-xs font-mono"
                          />
                        </div>
                        <div>
                          <label className="cf-label">Clips/Mo (-1=∞)</label>
                          <input
                            type="number"
                            value={pl.max_clips_per_month}
                            onChange={(e) =>
                              setPlans((prev) =>
                                prev.map((x) =>
                                  x.id === pl.id
                                    ? { ...x, max_clips_per_month: parseInt(e.target.value, 10) || -1 }
                                    : x
                                )
                              )
                            }
                            className="cf-input text-xs font-mono"
                          />
                        </div>
                      </div>
                      <Button size="sm" variant="secondary" className="w-full" onClick={() => handleSavePlan(pl)}>
                        <Save className="w-3.5 h-3.5" /> Update Plan
                      </Button>
                    </div>
                  ))}
                </div>
              </Card>

              {/* Activation / Promo Codes */}
              <Card className="p-5 space-y-4">
                <h2 className="text-sm font-bold text-cf-text flex items-center gap-2">
                  <KeyRound className="w-4 h-4 text-cf-accent" />
                  Customer Activation &amp; Promo Codes
                </h2>
                <form onSubmit={handleCreatePromo} className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 items-end">
                  <div>
                    <label className="cf-label">Plan</label>
                    <select value={promoPlanId} onChange={(e) => setPromoPlanId(e.target.value)} className="cf-select text-xs">
                      {plans.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="cf-label">Days</label>
                    <input type="number" min={1} value={promoDays} onChange={(e) => setPromoDays(parseInt(e.target.value, 10) || 30)} className="cf-input text-xs font-mono" />
                  </div>
                  <div>
                    <label className="cf-label">Max Uses</label>
                    <input type="number" min={1} value={promoUses} onChange={(e) => setPromoUses(parseInt(e.target.value, 10) || 1)} className="cf-input text-xs font-mono" />
                  </div>
                  <div>
                    <label className="cf-label">Custom (Optional)</label>
                    <input type="text" value={promoCustom} onChange={(e) => setPromoCustom(e.target.value)} placeholder="AUTO" className="cf-input text-xs font-mono uppercase" />
                  </div>
                  <Button type="submit" size="sm">
                    <Plus className="w-3.5 h-3.5" /> Generate Code
                  </Button>
                </form>

                {createdPlainCode && (
                  <div className="p-3 rounded-lg bg-cf-moss border border-cf-accent/45 flex items-center justify-between gap-3 text-xs">
                    <span>
                      Copy now (shown once): <strong className="font-mono text-cf-accent">{createdPlainCode}</strong>
                    </span>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={async () => {
                        await navigator.clipboard.writeText(createdPlainCode);
                        setCopiedCode(true);
                        setTimeout(() => setCopiedCode(false), 1500);
                      }}
                    >
                      {copiedCode ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                      Copy
                    </Button>
                  </div>
                )}

                <div className="space-y-1.5">
                  {promos.map((pr) => (
                    <div key={pr.id} className="px-3 py-2 rounded-lg bg-cf-deep border border-cf-border flex items-center justify-between text-xs font-mono">
                      <span>
                        {pr.code_hint} · {pr.plan_id} · {pr.duration_days}d · uses {pr.uses_count || 0}/{pr.max_uses}
                      </span>
                      <button
                        type="button"
                        onClick={() => handleDeletePromo(pr.id)}
                        className="p-1 text-cf-dim hover:text-cf-error"
                        aria-label="Revoke code"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function AdminPage() {
  return (
    <AuthGuard requireAdmin>
      <Suspense
        fallback={
          <div className="flex justify-center py-12">
            <Loader2 className="w-6 h-6 animate-spin text-cf-accent" />
          </div>
        }
      >
        <AdminDashboardContent />
      </Suspense>
    </AuthGuard>
  );
}
