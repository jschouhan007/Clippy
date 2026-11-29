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
}

export const VISUAL_EFFECT_OPTIONS: VisualEffectMeta[] = [
  { id: "none", label: "Clean Original", group: "Standard" },
  { id: "vibrant", label: "Vibrant Pop", group: "Trending" },
  { id: "neon_punch", label: "Neon Cyber Punch", group: "Trending" },
  { id: "teal_orange", label: "Blockbuster Teal & Orange", group: "Trending" },
  { id: "golden_hour", label: "Golden Hour Glow", group: "Trending" },
  { id: "high_contrast", label: "Punchy Crisp Contrast", group: "Trending" },
  { id: "kodak_film", label: "35mm Kodak Film", group: "Trending" },
  { id: "dreamy_soft", label: "Dreamy Editorial Soft", group: "Trending" },
  { id: "cinematic", label: "Cinematic LUT", group: "Standard" },
  { id: "cinematic_vignette", label: "Cinema Vignette", group: "Standard" },
  { id: "warm_vintage", label: "Warm Vintage", group: "Standard" },
  { id: "cool_blue", label: "Cool Blue", group: "Standard" },
  { id: "vignette", label: "Soft Vignette", group: "Standard" },
  { id: "sharpen", label: "Crisp Sharpen", group: "Standard" },
  { id: "noir", label: "Moody Noir B&W", group: "Standard" },
];

export function getCaptionStyleMeta(id: string): CaptionStyleMeta | undefined {
  return CAPTION_STYLE_OPTIONS.find((item) => item.id === id);
}
