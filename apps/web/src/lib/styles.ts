export interface CaptionStyleMeta {
  id: string;
  label: string;
  group: "Trending Pop" | "Box & Neon" | "Classic" | "Minimal";
  sample: string;
  defaultFontSize: number;
  primaryHex: string;
  accentHex: string;
  boxBg?: string;
  glowHex?: string;
  italic?: boolean;
  uppercase?: boolean;
  mono?: boolean;
  serif?: boolean;
}

export const CAPTION_STYLE_OPTIONS: CaptionStyleMeta[] = [
  // Trending Pop
  {
    id: "tiktok_pop",
    label: "TikTok Viral Pop 🔥",
    group: "Trending Pop",
    sample: "THIS CHANGED EVERYTHING",
    defaultFontSize: 58,
    primaryHex: "#FFFFFF",
    accentHex: "#C1FB79",
    uppercase: true,
  },
  {
    id: "beast_slam",
    label: "Beast Impact Slam 💥",
    group: "Trending Pop",
    sample: "WAIT FOR IT",
    defaultFontSize: 64,
    primaryHex: "#FFFF00",
    accentHex: "#FF3B30",
    uppercase: true,
  },
  {
    id: "creator_mint",
    label: "Creator Mint Pop ✨",
    group: "Trending Pop",
    sample: "Watch closely next",
    defaultFontSize: 52,
    primaryHex: "#FFFFFF",
    accentHex: "#A8FF60",
  },
  {
    id: "fire_gradient",
    label: "Viral Flame Pop 🔥",
    group: "Trending Pop",
    sample: "UNBELIEVABLE MOMENT",
    defaultFontSize: 58,
    primaryHex: "#FFFFFF",
    accentHex: "#FF7B00",
    uppercase: true,
  },
  {
    id: "hormozi",
    label: "Hormozi Pop",
    group: "Trending Pop",
    sample: "SECRET GROWTH HACK",
    defaultFontSize: 54,
    primaryHex: "#FFFFFF",
    accentHex: "#00FF66",
    uppercase: true,
  },
  {
    id: "mrbeast",
    label: "MrBeast High-Energy",
    group: "Trending Pop",
    sample: "INSANE CHALLENGE",
    defaultFontSize: 56,
    primaryHex: "#FFFF00",
    accentHex: "#FF2A2A",
    uppercase: true,
  },
  {
    id: "bold_hook",
    label: "Bold Hook",
    group: "Trending Pop",
    sample: "STOP SCROLLING",
    defaultFontSize: 54,
    primaryHex: "#FFFFFF",
    accentHex: "#FFFF00",
    uppercase: true,
  },
  // Box & Neon
  {
    id: "hormozi_pill",
    label: "Hormozi Highlight Box 🟨",
    group: "Box & Neon",
    sample: "BUILD REAL LEVERAGE",
    defaultFontSize: 54,
    primaryHex: "#FFFFFF",
    accentHex: "#FFE500",
    boxBg: "rgba(18, 20, 20, 0.88)",
    uppercase: true,
  },
  {
    id: "glass_box",
    label: "Frosted Glass Pill 🧊",
    group: "Box & Neon",
    sample: "Smooth frosted captions",
    defaultFontSize: 46,
    primaryHex: "#FFFFFF",
    accentHex: "#C1FB79",
    boxBg: "rgba(20, 24, 25, 0.82)",
  },
  {
    id: "neon_cyber",
    label: "Neon Cyber Glow ⚡",
    group: "Box & Neon",
    sample: "FUTURE IS HERE",
    defaultFontSize: 54,
    primaryHex: "#FFFFFF",
    accentHex: "#00FFFF",
    glowHex: "#FF00C8",
    uppercase: true,
  },
  {
    id: "neon_lime",
    label: "Acid Lime Cyber 🟢",
    group: "Box & Neon",
    sample: "NEXT LEVEL SPEED",
    defaultFontSize: 54,
    primaryHex: "#FFFFFF",
    accentHex: "#C1FB79",
    glowHex: "#22FF66",
    uppercase: true,
  },
  {
    id: "retro_arcade",
    label: "Retro Tech Terminal 💻",
    group: "Box & Neon",
    sample: "SYSTEM.READY()",
    defaultFontSize: 48,
    primaryHex: "#98FFB0",
    accentHex: "#FFFF00",
    uppercase: true,
    mono: true,
  },
  // Classic & Editorial
  {
    id: "serif_editorial",
    label: "Reels Serif Editorial ✍️",
    group: "Classic",
    sample: "The quiet truth inside",
    defaultFontSize: 50,
    primaryHex: "#F8F8F2",
    accentHex: "#FFE07B",
    italic: true,
    serif: true,
  },
  {
    id: "default",
    label: "Active Pill",
    group: "Classic",
    sample: "Clean karaoke focus",
    defaultFontSize: 48,
    primaryHex: "#FFFFFF",
    accentHex: "#FFFF00",
  },
  {
    id: "karaoke_yellow",
    label: "Karaoke Yellow",
    group: "Classic",
    sample: "Follow every word",
    defaultFontSize: 52,
    primaryHex: "#FFFFFF",
    accentHex: "#FFFF00",
  },
  {
    id: "karaoke_green",
    label: "Karaoke Green",
    group: "Classic",
    sample: "Highlight active pace",
    defaultFontSize: 52,
    primaryHex: "#FFFFFF",
    accentHex: "#00FF00",
  },
  {
    id: "podcast",
    label: "Podcast Mint",
    group: "Classic",
    sample: "Balanced dialogue style",
    defaultFontSize: 50,
    primaryHex: "#FFFFFF",
    accentHex: "#C1FB79",
  },
  // Minimal
  {
    id: "clean_white",
    label: "Clean White",
    group: "Minimal",
    sample: "Crisp readable subtitles",
    defaultFontSize: 46,
    primaryHex: "#FFFFFF",
    accentHex: "#FFFFFF",
  },
  {
    id: "minimal",
    label: "Minimal Subtle",
    group: "Minimal",
    sample: "Understated clean type",
    defaultFontSize: 42,
    primaryHex: "#FFFFFF",
    accentHex: "#FFFFFF",
  },
];

export interface VisualEffectMeta {
  id: string;
  label: string;
  group: "Trending" | "Standard";
  swatch?: string;
  previewCss?: string;
}

export const VISUAL_EFFECT_OPTIONS: VisualEffectMeta[] = [
  { id: "none", label: "Clean Original", group: "Standard", swatch: "#94A3B8", previewCss: "none" },
  { id: "vibrant", label: "Vibrant Pop", group: "Trending", swatch: "#22C55E", previewCss: "brightness(1.02) contrast(1.09) saturate(1.28)" },
  { id: "neon_punch", label: "Neon Cyber Punch", group: "Trending", swatch: "#D946EF", previewCss: "brightness(1.01) contrast(1.16) saturate(1.36)" },
  { id: "teal_orange", label: "Blockbuster Teal & Orange", group: "Trending", swatch: "#06B6D4", previewCss: "contrast(1.12) saturate(1.16) sepia(0.08) hue-rotate(-6deg)" },
  { id: "golden_hour", label: "Golden Hour Glow", group: "Trending", swatch: "#F59E0B", previewCss: "brightness(1.03) contrast(1.07) saturate(1.20) sepia(0.14)" },
  { id: "high_contrast", label: "Punchy Crisp Contrast", group: "Trending", swatch: "#F8FAFC", previewCss: "contrast(1.22) saturate(1.10)" },
  { id: "kodak_film", label: "35mm Kodak Film", group: "Trending", swatch: "#EA580C", previewCss: "brightness(1.02) contrast(1.08) saturate(0.92) sepia(0.12)" },
  { id: "dreamy_soft", label: "Dreamy Editorial Soft", group: "Trending", swatch: "#F472B6", previewCss: "brightness(1.03) contrast(1.03) saturate(1.10)" },
  { id: "cinematic", label: "Cinematic LUT", group: "Standard", swatch: "#10B981", previewCss: "brightness(1.01) contrast(1.10) saturate(1.08)" },
  { id: "cinematic_vignette", label: "Cinema Vignette", group: "Standard", swatch: "#059669", previewCss: "contrast(1.10) saturate(1.18)" },
  { id: "warm_vintage", label: "Warm Vintage", group: "Standard", swatch: "#D97706", previewCss: "brightness(1.02) contrast(1.04) saturate(0.95) sepia(0.18)" },
  { id: "cool_blue", label: "Cool Blue", group: "Standard", swatch: "#3B82F6", previewCss: "contrast(1.10) saturate(1.15) hue-rotate(8deg)" },
  { id: "vignette", label: "Soft Vignette", group: "Standard", swatch: "#64748B", previewCss: "contrast(1.03)" },
  { id: "sharpen", label: "Crisp Sharpen", group: "Standard", swatch: "#38BDF8", previewCss: "contrast(1.08) saturate(1.04)" },
  { id: "noir", label: "Moody Noir B&W", group: "Standard", swatch: "#18181B", previewCss: "grayscale(1) contrast(1.24) brightness(0.98)" },
];

export function getVisualEffectCss(id: string | null | undefined): string {
  const key = (id || "none").trim().toLowerCase();
  const found = VISUAL_EFFECT_OPTIONS.find((v) => v.id === key);
  return found?.previewCss || "none";
}

export function getCaptionStyleMeta(id: string): CaptionStyleMeta | undefined {
  return CAPTION_STYLE_OPTIONS.find((item) => item.id === id);
}
