"use client";

import React from "react";

interface ViralityBreakdownProps {
  scores: Record<string, number>;
}

const METRICS: { key: string; label: string; color: string }[] = [
  { key: "clickbait_hook", label: "Clickbait", color: "bg-amber-400" },
  { key: "retention_arc", label: "Retention", color: "bg-sky-400" },
  { key: "hook", label: "Hook", color: "bg-cf-accent" },
  { key: "strong_opening", label: "Opening", color: "bg-lime-300" },
  { key: "complete_thought", label: "Complete", color: "bg-emerald-400" },
  { key: "emotion", label: "Emotion", color: "bg-cf-error" },
  { key: "information", label: "Info", color: "bg-teal-400" },
  { key: "clarity", label: "Clarity", color: "bg-cf-muted" },
];

export const ViralityBreakdown: React.FC<ViralityBreakdownProps> = ({ scores }) => {
  const present = METRICS.filter((m) => scores[m.key] !== undefined);
  if (!present.length) return null;

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-x-3.5 gap-y-2 pt-1.5">
      {present.map((m) => {
        const val = Math.max(0, Math.min(1, scores[m.key] || 0));
        const pct = Math.round(val * 100);
        return (
          <div key={m.key} className="space-y-1">
            <div className="flex items-center justify-between text-[10px] text-cf-dim">
              <span className="font-medium">{m.label}</span>
              <span className="font-mono tabular-nums text-cf-muted font-semibold">{pct}%</span>
            </div>
            <div className="h-1.5 rounded-full bg-cf-deep border border-cf-border/60 overflow-hidden">
              <div
                className={`h-full rounded-full ${m.color} transition-all duration-300`}
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};
