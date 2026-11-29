export interface Project {
  id: string;
  name: string;
  source_path: string;
  source_hash?: string;
  duration?: number;
  width?: number;
  height?: number;
  fps?: number;
  codec?: string;
  has_audio: boolean;
  status: string;
  progress?: number | null;
  stage_message?: string | null;
  error?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface CandidateClip {
  id: string;
  start: number;
  end: number;
  duration: number;
  text?: string;
  scores: Record<string, number>;
  rationale?: string;
}

export interface RenderManifestClip {
  index: number;
  clip_id: string;
  duration: number;
  tracking_mode?: string;
  fallback_reason?: string | null;
  qa_passed?: boolean;
  qa_warnings?: string[];
  label?: string;
  caption_style?: string;
  visual_effect?: string;
  fx_style?: string;
  hook_text?: string | null;
}

export interface RenderJob {
  id: string;
  project_id: string;
  status: "pending" | "running" | "done" | "failed" | "cancelled";
  progress: number;
  output_paths: string[];
  error?: string | null;
  stage_message?: string | null;
  manifest?: {
    kind?: string;
    platform?: string;
    width?: number;
    height?: number;
    aspect_ratio?: string;
    encoder?: string;
    stage_message?: string;
    clip_id?: string;
    clips?: RenderManifestClip[];
    variants?: RenderManifestClip[];
  } | null;
  created_at?: string;
}

export interface ProviderStatus {
  local_only: boolean;
  llm_provider: string;
  llm_model: string;
  has_api_key: boolean;
  openrouter_model?: string;
  has_openrouter_key?: boolean;
  whisper_provider?: string;
  whisper_model: string;
  whisper_device: string;
  active_tier: "local" | "hosted";
  hw_encoder?: string;
  gpu_accelerated?: boolean;
}

export interface SocialMetadata {
  titles: string[];
  hook_overlay: string;
  description: string;
  hashtags: string[];
  model: string;
}

export type EditStyle = "clean" | "punchy" | "cinematic" | "chaotic";

export interface FxCueSummary {
  cue_id: string;
  kind: string;
  clock: "S" | "E" | "F";
  start: number;
  end?: number | null;
  intensity?: number;
}

export interface FxSceneSummary {
  clip_id: string;
  scene_id: string;
  style: EditStyle;
  seed: number;
  duration_e: number;
  duration_f: number;
  width?: number;
  height?: number;
  has_warp?: boolean;
  has_hook?: boolean;
  cue_kinds?: string[];
  cues: FxCueSummary[];
}

export interface FxPreview {
  project_id: string;
  style: EditStyle;
  seed: number;
  clips: FxSceneSummary[];
  note?: string | null;
  available: boolean;
}

export interface StylePreset {
  id: string;
  name: string;
  caption_style: string;
  visual_effect: string;
  platform: string;
  fx_style: string;
  burn_captions: boolean;
  punch_in: boolean;
  tighten_silence: boolean;
  pad_colour: string;
  music_path: string | null;
  watermark_path: string | null;
  watermark_position: string;
  watermark_opacity: number;
  watermark_scale: number;
  caption_font_size?: number | null;
  builtin: boolean;
}

export type Platform =
  | "tiktok"
  | "youtube_shorts"
  | "instagram_reels"
  | "instagram_post"
  | "linkedin"
  | "twitter"
  | "youtube"
  | "square"
  | "landscape";

export interface TranscriptWordItem {
  word?: string;
  text?: string;
  start: number;
  end: number;
  probability?: number;
  confidence?: number;
}

export interface TranscriptSegmentItem {
  id: number;
  start: number;
  end: number;
  text: string;
  speaker_id?: string | null;
  words: TranscriptWordItem[];
}

export interface TranscriptResponse {
  project_id: string;
  language: string;
  duration: number;
  word_count: number;
  words: { word: string; start: number; end: number; probability: number }[];
  segments: TranscriptSegmentItem[];
}

export interface CropOverride {
  lock_x?: number | null;
  lock_y?: number | null;
  target_face_index?: number | null;
  framing_mode: "auto" | "cropped" | "single_speaker" | "interview_split" | "blurred_fit" | "center";
  focal_bias_x: number;
}

export interface CropKeyframe {
  t: number;
  crop_x: number;
  crop_y: number;
  focal_x: number;
  face_detected: boolean;
  is_cut: boolean;
}

export interface ProtectedHeadBox {
  x: number;
  y: number;
  width: number;
  height: number;
  track_id?: number | null;
  kind: string;
  partially_clipped: boolean;
  clipped_edges?: string[];
}

export interface CropObservationBox {
  x: number;
  y: number;
  width: number;
  height: number;
  center_x: number;
  center_y: number;
  mouth_activity: number;
  is_speaking: boolean;
  kind: string;
  track_id?: number | null;
  confidence?: number;
  head_box?: ProtectedHeadBox | null;
  partially_clipped?: boolean;
  interpolated?: boolean;
  source?: string;
}

export interface CropObservation {
  t: number;
  boxes: CropObservationBox[];
  active_index: number | null;
  speech_energy: number;
  is_scene_change: boolean;
  scene_id?: number;
  shot_id?: number;
  frame_id?: number;
  protected_union?: number[] | null;
  feasible_x_range?: number[] | null;
  feasible_y_range?: number[] | null;
  actual_crop_box?: { x: number; y: number; width: number; height: number } | null;
  shot_layout?: string;
}

export interface ShotFramingPlan {
  shot_id: number;
  scene_id: number;
  start_t: number;
  end_t: number;
  layout: string;
  tracking_mode: string;
  fallback_reason: string | null;
  crop_box?: { x: number; y: number; width: number; height: number } | null;
  validation_passed: boolean;
  is_stationary?: boolean;
  max_speed_px_s?: number;
  max_accel_px_s2?: number;
}

export interface CropPreviewResponse {
  clip_id: string;
  platform: string;
  aspect_ratio: string;
  source_width: number;
  source_height: number;
  crop_width: number;
  crop_height: number;
  target_width: number;
  target_height: number;
  tracking_mode: string;
  fallback_reason: string | null;
  is_two_person: boolean;
  faces_in_caption_zone: boolean;
  crop_box: { x: number; y: number; width: number; height: number };
  keyframes: CropKeyframe[];
  observations: CropObservation[];
  shots?: ShotFramingPlan[];
  override?: Partial<CropOverride>;
}

export interface ProjectBranding {
  brand_color?: string | null;
  watermark_path?: string | null;
  watermark_position: string;
  watermark_opacity: number;
  watermark_scale: number;
  music_track?: string | null;
  speech_cleanup: boolean;
  intro_text?: string | null;
  outro_text?: string | null;
  has_logo: boolean;
}

export interface MusicTrack {
  id: string;
  name: string;
  mood: string;
  bpm: number;
  duration_seconds: number;
  description: string;
  path?: string;
}

export interface SceneBoundary {
  index: number;
  start: number;
  end: number;
  score: number;
}

export interface DiarizationResult {
  speaker_count: number;
  speakers: { speaker_id: string; label: string; total_seconds: number; segment_count: number }[];
  segments: {
    segment_index: number;
    start: number;
    end: number;
    text: string;
    speaker_id: string;
    speaker_label: string;
    confidence: number;
  }[];
  method: string;
}

export interface AnalyticsSummary {
  total_records: number;
  total_views: number;
  total_likes: number;
  avg_completion_rate: number | null;
  top_platform: string | null;
  top_caption_style: string | null;
  top_visual_effect: string | null;
  top_style_preset: string | null;
  preferred_duration: number | null;
  by_platform: Record<string, { count: number; views: number; likes: number; score: number }>;
  by_caption_style: Record<string, { count: number; views: number; likes: number; score: number }>;
}

export interface ClipAnalyticsItem {
  id: string;
  project_id: string;
  clip_id: string;
  platform: string;
  style_preset?: string | null;
  caption_style?: string | null;
  visual_effect?: string | null;
  duration?: number | null;
  views: number;
  likes: number;
  comments: number;
  shares: number;
  watch_time_avg?: number | null;
  completion_rate?: number | null;
  is_winner: boolean;
  notes?: string | null;
  created_at?: string | null;
}

export interface PublishRecord {
  id: string;
  project_id: string;
  clip_id?: string | null;
  platform: string;
  title: string;
  status: string;
  remote_id?: string | null;
  remote_url?: string | null;
  error?: string | null;
  created_at?: string | null;
}
