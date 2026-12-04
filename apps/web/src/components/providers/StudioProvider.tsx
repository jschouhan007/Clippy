"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { CheckCircle2, AlertCircle, Info, X } from "lucide-react";
import { api } from "@/lib/api";
import { AuthUser } from "@/types";

type Theme = "dark" | "light";
type ToastType = "success" | "error" | "info";

interface ToastItem {
  id: string;
  type: ToastType;
  message: string;
}

interface StudioContextValue {
  theme: Theme;
  toggleTheme: () => void;
  user: AuthUser | null;
  authLoading: boolean;
  googleOAuthEnabled: boolean;
  refreshAuth: () => Promise<AuthUser | null>;
  logout: () => Promise<void>;
  toast: {
    success: (msg: string) => void;
    error: (msg: string) => void;
    info: (msg: string) => void;
  };
}

const StudioContext = createContext<StudioContextValue | null>(null);

export function useStudio() {
  const ctx = useContext(StudioContext);
  if (!ctx) {
    throw new Error("useStudio must be used inside StudioProvider");
  }
  return ctx;
}

export const StudioProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [theme, setTheme] = useState<Theme>("dark");
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState<boolean>(true);
  const [googleOAuthEnabled, setGoogleOAuthEnabled] = useState<boolean>(false);

  const refreshAuth = useCallback(async (): Promise<AuthUser | null> => {
    try {
      const res = await api.getMe();
      setGoogleOAuthEnabled(Boolean(res.google_oauth_enabled));
      if (res.authenticated && res.user) {
        setUser(res.user);
        return res.user;
      }
      setUser(null);
      return null;
    } catch {
      setUser(null);
      return null;
    } finally {
      setAuthLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // ignore
    }
    setUser(null);
  }, []);

  useEffect(() => {
    try {
      const m = document.cookie.match(/(?:^|; )clipcat-theme=([^;]+)/);
      const fromCookie = m ? decodeURIComponent(m[1]) : null;
      const saved = (fromCookie || localStorage.getItem("clipcat-theme") || localStorage.getItem("clipforge-theme")) as Theme | null;
      if (saved === "light" || saved === "dark") {
        setTheme(saved);
        document.documentElement.classList.toggle("dark", saved === "dark");
      }
    } catch {
      // ignore SSR / privacy restrictions
    }
    refreshAuth();
  }, [refreshAuth]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => {
      const next = prev === "dark" ? "light" : "dark";
      document.documentElement.classList.toggle("dark", next === "dark");
      try {
        localStorage.setItem("clipcat-theme", next);
        document.cookie = `clipcat-theme=${next}; path=/; max-age=31536000; SameSite=Lax`;
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const pushToast = useCallback((type: ToastType, message: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev.slice(-4), { id, type, message }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const dismiss = (id: string) => setToasts((prev) => prev.filter((t) => t.id !== id));

  const toast = useMemo(
    () => ({
      success: (msg: string) => pushToast("success", msg),
      error: (msg: string) => pushToast("error", msg),
      info: (msg: string) => pushToast("info", msg),
    }),
    [pushToast]
  );

  const contextValue = useMemo(
    () => ({
      theme,
      toggleTheme,
      user,
      authLoading,
      googleOAuthEnabled,
      refreshAuth,
      logout,
      toast,
    }),
    [theme, toggleTheme, user, authLoading, googleOAuthEnabled, refreshAuth, logout, toast]
  );

  return (
    <StudioContext.Provider value={contextValue}>
      {children}

      {/* Floating Toast Stack */}
      <div className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 max-w-sm w-full pointer-events-none px-4 sm:px-0">
        {toasts.map((item) => (
          <div
            key={item.id}
            className={`pointer-events-auto flex items-start gap-2.5 p-3.5 rounded-xl border shadow-2xl backdrop-blur-md text-xs font-medium transition-colors ${
              item.type === "success"
                ? "bg-cf-moss/95 border-cf-accent/40 text-cf-text"
                : item.type === "error"
                ? "bg-cf-panel/95 border-cf-error/45 text-cf-text"
                : "bg-cf-panel/95 border-cf-border text-cf-text"
            }`}
          >
            {item.type === "success" && (
              <CheckCircle2 className="w-4 h-4 text-cf-accent shrink-0 mt-0.5" />
            )}
            {item.type === "error" && (
              <AlertCircle className="w-4 h-4 text-cf-error shrink-0 mt-0.5" />
            )}
            {item.type === "info" && (
              <Info className="w-4 h-4 text-cf-accent shrink-0 mt-0.5" />
            )}
            <span className="flex-1 leading-relaxed">{item.message}</span>
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              className="text-cf-dim hover:text-cf-text transition-colors"
              aria-label="Dismiss notification"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>
    </StudioContext.Provider>
  );
};
