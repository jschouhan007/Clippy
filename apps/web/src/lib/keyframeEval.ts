import { EasingType, KeyframeTrack, TimelineEffectEvent } from "@/types";

function clamp01(u: number): number {
  return Math.max(0, Math.min(1, u));
}

function cubicBezierSample(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  t: number
): number {
  const targetX = clamp01(t);
  if (targetX <= 0) return 0;
  if (targetX >= 1) return 1;
  const cx = (u: number) => {
    const inv = 1 - u;
    return 3 * inv * inv * u * x1 + 3 * inv * u * u * x2 + u * u * u;
  };
  const cy = (u: number) => {
    const inv = 1 - u;
    return 3 * inv * inv * u * y1 + 3 * inv * u * u * y2 + u * u * u;
  };
  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 18; i++) {
    const mid = 0.5 * (lo + hi);
    if (cx(mid) < targetX) lo = mid;
    else hi = mid;
  }
  return cy(0.5 * (lo + hi));
}

export function applyEasing(
  progress: number,
  easing: EasingType,
  bezier: [number, number, number, number] = [0.42, 0, 0.58, 1]
): number {
  const u = clamp01(progress);
  if (easing === "hold") return u < 1 ? 0 : 1;
  if (easing === "linear") return u;
  if (easing === "ease_in") return u * u * u;
  if (easing === "ease_out") {
    const inv = 1 - u;
    return 1 - inv * inv * inv;
  }
  if (easing === "smooth") return u * u * (3 - 2 * u);
  if (easing === "cubic_bezier") return cubicBezierSample(bezier[0], bezier[1], bezier[2], bezier[3], u);
  if (u < 0.5) return 2 * u * u;
  return 1 - Math.pow(-2 * u + 2, 2) / 2;
}

export function evaluateKeyframeTrack(
  track: KeyframeTrack,
  t: number,
  fallback = 0
): number {
  if (!track.enabled || !track.keyframes.length) return fallback;
  const kfs = [...track.keyframes].sort((a, b) => a.t - b.t);
  if (kfs.length === 1) return kfs[0].value;

  const k0 = kfs[0].t;
  const kEnd = kfs[kfs.length - 1].t;
  const span = kEnd - k0;
  let effT = t;
  if (span > 1e-6 && track.loop_mode !== "none" && t > k0) {
    const rel = t - k0;
    if (track.loop_mode === "loop") {
      effT = k0 + (rel % span);
    } else if (track.loop_mode === "pingpong") {
      const cyc = rel % (2 * span);
      effT = k0 + (cyc <= span ? cyc : 2 * span - cyc);
    }
  }

  if (effT <= k0) return kfs[0].value;
  if (effT >= kEnd) return kfs[kfs.length - 1].value;

  for (let i = 0; i < kfs.length - 1; i++) {
    const a = kfs[i];
    const b = kfs[i + 1];
    if (effT >= a.t && effT <= b.t) {
      const dt = Math.max(1e-6, b.t - a.t);
      const eased = applyEasing((effT - a.t) / dt, a.easing, a.bezier);
      return a.value + (b.value - a.value) * eased;
    }
  }
  return kfs[kfs.length - 1].value;
}

export function computeLivePreviewTransform(
  t: number,
  events: TimelineEffectEvent[],
  globalTracks: KeyframeTrack[],
  colorLook: string,
  beatMarkers: number[]
): {
  transform: string;
  filter: string;
  vignetteOpacity: number;
  activeBadges: TimelineEffectEvent[];
  hasProgressBar: boolean;
} {
  let zoom = 1;
  let rotateDeg = 0;
  let brightness = 1;
  let contrast = 1;
  let saturate = 1;
  let blurPx = 0;
  let vignetteOpacity = 0;
  let hasProgressBar = false;

  // Color preset baseline approximation
  const lookMap: Record<string, [number, number, number, number]> = {
    cinematic: [1.01, 1.1, 1.08, 0.12],
    teal_orange: [1.0, 1.12, 1.14, 0.1],
    vintage: [1.02, 1.04, 0.88, 0.25],
    noir_bw: [0.98, 1.24, 0.0, 0.35],
    warm_sunset: [1.03, 1.07, 1.16, 0.1],
    cool_cyber: [1.0, 1.12, 1.18, 0.12],
    vibrant: [1.02, 1.09, 1.28, 0.0],
    high_contrast: [1.0, 1.22, 1.1, 0.05],
    golden_hour: [1.02, 1.07, 1.18, 0.08],
    moody_dark: [0.95, 1.16, 0.9, 0.45],
  };
  if (colorLook && lookMap[colorLook]) {
    const [b, c, s, v] = lookMap[colorLook];
    brightness = b;
    contrast = c;
    saturate = s;
    vignetteOpacity = v;
  }

  const tracks = [...globalTracks];
  const activeBadges: TimelineEffectEvent[] = [];

  for (const ev of events) {
    if (!ev.enabled) continue;
    if (ev.effect_id === "gfx_progress_bar") {
      hasProgressBar = true;
    }
    if (ev.effect_id.startsWith("color_") && ev.effect_id === "color_custom_eq") {
      brightness += Number(ev.params.brightness || 0);
      contrast = Number(ev.params.contrast ?? contrast);
      saturate = Number(ev.params.saturation ?? saturate);
      vignetteOpacity = Math.max(vignetteOpacity, Number(ev.params.vignette || 0));
    }
    if (t < ev.start || t > ev.end) continue;

    if (ev.keyframes?.length) {
      tracks.push(...ev.keyframes);
    }

    const eid = ev.effect_id;
    const frac = clamp01((t - ev.start) / Math.max(0.1, ev.end - ev.start));
    if (eid === "cam_smart_zoom" || eid === "soc_punch_zoom") {
      const env = Math.sin(Math.PI * frac);
      zoom = Math.max(zoom, 1 + 0.12 * ev.intensity * env);
    } else if (eid === "cam_push_in") {
      zoom = Math.max(zoom, 1 + 0.14 * ev.intensity * frac);
    } else if (eid === "cam_pull_out") {
      zoom = Math.max(zoom, 1 + 0.14 * ev.intensity * (1 - frac));
    } else if (eid === "cam_rotation") {
      rotateDeg += 4 * ev.intensity * Math.sin(Math.PI * frac);
    } else if (eid === "vfx_blur") {
      blurPx += 6 * ev.intensity;
    } else if (eid === "vfx_vignette") {
      vignetteOpacity = Math.max(vignetteOpacity, 0.5 * ev.intensity);
    } else if (eid === "aud_beat_zoom" && beatMarkers.some((bm) => Math.abs(bm - t) <= 0.14)) {
      zoom = Math.max(zoom, 1 + 0.09 * ev.intensity);
    } else if (eid.startsWith("gfx_") || eid.startsWith("soc_")) {
      activeBadges.push(ev);
    }
  }

  for (const tr of tracks) {
    if (!tr.enabled || !tr.keyframes.length) continue;
    const val = evaluateKeyframeTrack(tr, t, 1);
    if (tr.property === "crop_zoom" || tr.property === "scale") zoom = Math.max(0.5, Math.min(2.2, val));
    else if (tr.property === "rotation") rotateDeg = val;
    else if (tr.property === "brightness") brightness = 1 + val;
    else if (tr.property === "contrast") contrast = val;
    else if (tr.property === "saturation") saturate = val;
  }

  return {
    transform: `scale(${zoom.toFixed(3)}) rotate(${rotateDeg.toFixed(2)}deg)`,
    filter: `brightness(${brightness.toFixed(3)}) contrast(${contrast.toFixed(3)}) saturate(${saturate.toFixed(3)}) blur(${blurPx.toFixed(1)}px)`,
    vignetteOpacity,
    activeBadges,
    hasProgressBar,
  };
}
