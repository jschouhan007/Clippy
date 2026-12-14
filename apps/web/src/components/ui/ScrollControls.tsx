"use client";

import React, { useEffect, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";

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
    const onScroll = () => {
      const y = window.scrollY || document.documentElement.scrollTop || 0;
      const docH = document.documentElement.scrollHeight || 0;
      const winH = window.innerHeight || 0;
      setScrollY(y);
      setNearBottom(docH > winH + 160 && y + winH >= docH - 140);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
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
      className="fixed bottom-4 right-4 z-40 flex items-center gap-1.5 px-2.5 py-1.5 rounded-full bg-cf-panel/95 backdrop-blur-md border border-cf-border shadow-xl text-[11px] font-medium"
      role="navigation"
      aria-label="Quick page scroll controls"
    >
      {sections.map((sec) => (
        <button
          key={sec.id}
          type="button"
          onClick={() => jumpTo(sec.id)}
          className="hidden sm:inline-flex px-2 py-1 rounded-full text-cf-muted hover:text-cf-accent hover:bg-cf-raised transition-colors cursor-pointer"
        >
          {sec.label}
        </button>
      ))}
      {sections.length > 0 && (
        <span className="hidden sm:inline-block w-px h-3.5 bg-cf-border" />
      )}
      <button
        type="button"
        onClick={scrollToTop}
        disabled={scrollY < 100}
        title="Scroll to Top"
        className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-cf-text hover:text-cf-accent hover:bg-cf-raised disabled:opacity-35 disabled:cursor-not-allowed transition-colors cursor-pointer"
      >
        <ArrowUp className="w-3.5 h-3.5" />
        <span>Top</span>
      </button>
      <button
        type="button"
        onClick={scrollToBottom}
        disabled={nearBottom}
        title="Scroll to Bottom"
        className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-cf-text hover:text-cf-accent hover:bg-cf-raised disabled:opacity-35 disabled:cursor-not-allowed transition-colors cursor-pointer"
      >
        <ArrowDown className="w-3.5 h-3.5" />
        <span>Bottom</span>
      </button>
    </div>
  );
};
