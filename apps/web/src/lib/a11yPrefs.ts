import { A11Y_PREFS_STORAGE_KEY } from "@/lib/smartConnect";

export interface A11yPrefs {
  highContrast: boolean;
  reduceMotion: boolean;
}

export function getA11yPrefs(): A11yPrefs {
  if (typeof window === "undefined") {
    return { highContrast: false, reduceMotion: false };
  }
  try {
    const raw = window.localStorage.getItem(A11Y_PREFS_STORAGE_KEY);
    if (!raw) return { highContrast: false, reduceMotion: false };
    const parsed = JSON.parse(raw) as Partial<A11yPrefs>;
    return {
      highContrast: Boolean(parsed.highContrast),
      reduceMotion: Boolean(parsed.reduceMotion),
    };
  } catch {
    return { highContrast: false, reduceMotion: false };
  }
}

export function applyA11yPrefsToDom(prefs: A11yPrefs): void {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("cf-high-contrast", prefs.highContrast);
  document.documentElement.classList.toggle("cf-reduce-motion", prefs.reduceMotion);
}

export function saveA11yPrefs(prefs: A11yPrefs): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(A11Y_PREFS_STORAGE_KEY, JSON.stringify(prefs));
  applyA11yPrefsToDom(prefs);
  window.dispatchEvent(new CustomEvent("clipcat:a11y-changed", { detail: prefs }));
}
