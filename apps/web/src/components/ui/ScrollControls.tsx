"use client";

import React, { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, Compass } from "lucide-react";

export interface ScrollSectionLink {
  id: string;
  label: string;
}

export const ScrollControls: React.FC<{ sections?: ScrollSectionLink[] }> = ({
  sections = [],
}) => {
  const [scrollY, setScrollY] = useState(0);
  const [nearBottom, setNearBottom] = useState(false);

  useEffect(() => {
    let rafId = 0;
    const measure = () => {
      rafId = 0;
      const y = window.scrollY || document.documentElement.scrollTop || 0;
      const docH = document.documentElement.scrollHeight || 0;
      const winH = window.innerHeight || 0;
      setScrollY(y);
      setNearBottom(docH > winH + 160 && y + winH >= docH - 140);
    };
    const onScroll = () => {
      if (!rafId) {
        rafId = window.requestAnimationFrame(measure);
      }
    };
    measure();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, []);

  const scrollToTop = () => window.scrollTo({ top: 0, behavior: "smooth" });
  const scrollToBottom = () =>
    window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "smooth" });
  const jumpTo = (id: string) => {
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  return (
    <div
      className="fixed bottom-5 right-5 z-40 flex items-center gap-1 px-2 py-1.5 rounded-full bg-cf-panel/95 border border-cf-border/90 shadow-[0_12px_32px_-8px_rgba(0,0,0,0.65)] text-[11px] font-medium"
      role="navigation"
      aria-label="Quick page scroll controls"
    >
      {sections.length > 0 && (
        <Compass className="hidden sm:block w-3.5 h-3.5 text-cf-accent/80 ml-1 mr-0.5 shrink-0" />
      )}
      {sections.map((sec) => (
        <button
          key={sec.id}
          type="button"
          onClick={() => jumpTo(sec.id)}
          className="hidden sm:inline-flex px-2.5 py-1 rounded-full text-cf-muted hover:text-cf-accent hover:bg-cf-raised/90 transition-all duration-150 cursor-pointer"
        >
          {sec.label}
        </button>
      ))}
      {sections.length > 0 && (
        <span className="hidden sm:inline-block w-px h-3.5 bg-cf-border/80 mx-0.5" />
      )}
      <button
        type="button"
        onClick={scrollToTop}
        disabled={scrollY < 100}
        title="Scroll to Top"
        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-cf-text hover:text-cf-accent hover:bg-cf-raised/90 disabled:opacity-35 disabled:cursor-not-allowed transition-all duration-150 cursor-pointer"
      >
        <ArrowUp className="w-3.5 h-3.5" />
        <span>Top</span>
      </button>
      <button
        type="button"
        onClick={scrollToBottom}
        disabled={nearBottom}
        title="Scroll to Bottom"
        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-cf-text hover:text-cf-accent hover:bg-cf-raised/90 disabled:opacity-35 disabled:cursor-not-allowed transition-all duration-150 cursor-pointer"
      >
        <ArrowDown className="w-3.5 h-3.5" />
        <span>Bottom</span>
      </button>
    </div>
  );
};
