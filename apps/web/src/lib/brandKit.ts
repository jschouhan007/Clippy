import { Studio3CaptionStyleMode, Studio3Language } from "@/types";

export const BRAND_KIT_STORAGE_KEY = "clipcat.brand_kit.v1";

export interface BrandKit {
  channelName: string;
  watermarkHandle: string;
  defaultLanguage: Studio3Language;
  defaultVoiceId: string;
  defaultCaptionStyle: Studio3CaptionStyleMode;
  defaultOutroText: string;
}

export const DEFAULT_BRAND_KIT: BrandKit = {
  channelName: "",
  watermarkHandle: "",
  defaultLanguage: "en",
  defaultVoiceId: "male_deep",
  defaultCaptionStyle: "karaoke",
  defaultOutroText: "Follow for Part 2!",
};

export function getBrandKit(): BrandKit {
  if (typeof window === "undefined") return { ...DEFAULT_BRAND_KIT };
  try {
    const raw = window.localStorage.getItem(BRAND_KIT_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_BRAND_KIT };
    const parsed = JSON.parse(raw) as Partial<BrandKit>;
    return {
      ...DEFAULT_BRAND_KIT,
      ...parsed,
    };
  } catch {
    return { ...DEFAULT_BRAND_KIT };
  }
}

export function saveBrandKit(kit: BrandKit): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(BRAND_KIT_STORAGE_KEY, JSON.stringify(kit));
  window.dispatchEvent(new CustomEvent("clipcat:brand-kit-changed", { detail: kit }));
}
