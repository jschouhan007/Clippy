import { SERIES_GLOSSARY_STORAGE_KEY } from "@/lib/smartConnect";

function normalizeSeriesKey(title: string): string {
  return title
    .toLowerCase()
    .replace(/\b(?:chapter|ch\.?|ep\.?|episode)\s*\d+.*$/i, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

export function loadSeriesGlossary(seriesTitle: string): string {
  if (typeof window === "undefined") return "";
  const key = normalizeSeriesKey(seriesTitle);
  if (!key) return "";
  try {
    const raw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
    if (!raw) return "";
    const map = JSON.parse(raw) as Record<string, string>;
    return map[key] || "";
  } catch {
    return "";
  }
}

export function saveSeriesGlossary(seriesTitle: string, glossaryText: string): void {
  if (typeof window === "undefined") return;
  const key = normalizeSeriesKey(seriesTitle);
  if (!key) return;
  try {
    const raw = window.localStorage.getItem(SERIES_GLOSSARY_STORAGE_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, string>) : {};
    const clean = glossaryText.trim();
    if (!clean) {
      delete map[key];
    } else {
      map[key] = clean;
    }
    window.localStorage.setItem(SERIES_GLOSSARY_STORAGE_KEY, JSON.stringify(map));
    window.dispatchEvent(new CustomEvent("clipcat:glossary-changed", { detail: map }));
  } catch {
    // Ignore storage quota errors
  }
}

export interface Studio3DraftSnapshot {
  savedAt: string;
  characterNames: string;
  customInstruction: string;
  narrations: Record<string, string>;
}

function draftKey(jobId: string): string {
  return `clipcat.s3_draft.v1.${jobId}`;
}

export function saveStudio3Draft(jobId: string, draft: Omit<Studio3DraftSnapshot, "savedAt">): void {
  if (typeof window === "undefined" || !jobId) return;
  try {
    const snapshot: Studio3DraftSnapshot = {
      ...draft,
      savedAt: new Date().toISOString(),
    };
    window.localStorage.setItem(draftKey(jobId), JSON.stringify(snapshot));
  } catch {
    // Ignore quota errors
  }
}

export function loadStudio3Draft(jobId: string): Studio3DraftSnapshot | null {
  if (typeof window === "undefined" || !jobId) return null;
  try {
    const raw = window.localStorage.getItem(draftKey(jobId));
    if (!raw) return null;
    return JSON.parse(raw) as Studio3DraftSnapshot;
  } catch {
    return null;
  }
}

export function clearStudio3Draft(jobId: string): void {
  if (typeof window === "undefined" || !jobId) return;
  try {
    window.localStorage.removeItem(draftKey(jobId));
  } catch {
    // Ignore errors
  }
}
