export interface ProbedUrlInfo {
  url: string;
  title: string;
  duration?: number | null;
  thumbnail?: string | null;
  uploader?: string | null;
  video_id?: string | null;
  max_width?: number | null;
  max_height?: number | null;
  available_heights: number[];
  best_quality_label: string;
  preview_url?: string | null;
}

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
  hook_caption?: string | null;
  retention_highlights?: string[];
}

export interface RenderManifestClip {
  index: number;
  clip_id: string;
  duration: number;
  tracking_mode?: string;
  fallback_reason?: string | null;
  qa_passed?: boolean;
  qa_warnings?: string[];
  qa_details?: {
    pix_fmt?: string;
    video_bitrate_kbps?: number;
    audio_bitrate_kbps?: number;
    fps?: number;
    black_frame_ratio?: number;
    [key: string]: unknown;
  };
  label?: string;
  caption_style?: string;
  visual_effect?: string;
  fx_style?: string;
  hook_text?: string | null;
}

export type ExportQualityLevel = "standard" | "high" | "maximum";
export type ExportResolutionProfile = "auto_source" | "source" | "720p" | "1080p" | "1440p" | "4k";
export type ExportFpsMode = "source" | "24" | "30" | "60";
export type ExportVideoCodec = "h264" | "h265";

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
    fps?: number;
    quality_level?: string;
    resolution_profile?: string;
    video_codec?: string;
    crf?: number;
    source_hdr_tonemapped?: boolean;
    encoder?: string;
    voice_id?: string;
    tts_provider?: string;
    tts_model?: string;
    timing_kind?: "provider_exact" | "estimated" | "none";
    stage_message?: string;
    clip_id?: string;
    clips?: RenderManifestClip[];
    variants?: RenderManifestClip[];
  } | null;
  created_at?: string;
}

export interface ProviderDescriptor {
  provider_id: string;
  display_name: string;
  model_id: string;
  is_remote: boolean;
  configured: boolean;
  state: "configured" | "available" | "disabled" | "rate-limited" | "error" | "not checked";
  capabilities: {
    text: boolean;
    image: boolean;
    video: boolean;
    tts: boolean;
    timings: boolean;
    streaming: boolean;
    asr: boolean;
  };
  reason: string;
}

export interface ProjectVisualConsentInfo {
  project_id: string;
  global_visual_enabled: boolean;
  local_only: boolean;
  provider: string;
  model: string;
  disclosure: string;
  consent: {
    approved: boolean;
    acknowledged_disclosure: boolean;
    approved_for_source_hash: string;
    valid_for_current_source: boolean;
    recorded_at?: string | null;
    revoked_at?: string | null;
  };
  visual_analysis_status?: {
    status: "completed" | "skipped" | "failed";
    skip_reason?: string | null;
    provider?: string;
    model?: string;
    frames_sent?: number;
    frames_skipped_privacy?: number;
    batches_completed?: number;
    batches_total?: number;
    summary?: string;
    source_hash?: string;
  } | null;
}

export interface ProviderStatus {
  local_only: boolean;
  llm_provider: string;
  llm_model: string;
  has_api_key: boolean;
  openrouter_model?: string;
  has_openrouter_key?: boolean;
  has_fish_key?: boolean;
  has_groq_key?: boolean;
  cloud_visual_enabled?: boolean;
  cloud_visual_require_project_consent?: boolean;
  visual_model?: string;
  tts_order?: string[];
  providers?: Record<string, ProviderDescriptor>;
  whisper_provider?: string;
  whisper_model: string;
  whisper_device: string;
  active_tier: "local" | "hybrid" | "hosted";
  remote_mode?: boolean;
  cuda_available?: boolean;
  hw_encoder?: string;
  hw_decoder?: string | null;
  gpu_accelerated?: boolean;
  cpu_thread_budget?: number;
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
  character_id?: string | null;
  character_name?: string | null;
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
  character_focus_used?: string[];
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

export interface UserEntitlement {
  has_access: boolean;
  is_unlimited: boolean;
  status: string;
  plan_id: string | null;
  plan_name: string | null;
  clips_used: number;
  clips_limit: number;
  projects_limit: number;
  current_period_end: string | null;
}

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  auth_provider: string;
  avatar_url?: string | null;
  is_admin: boolean;
  is_active: boolean;
  entitlement: UserEntitlement;
  created_at?: string | null;
}

export interface SubscriptionPlan {
  id: string;
  name: string;
  tagline: string;
  price_monthly_cents: number;
  currency: string;
  max_clips_per_month: number;
  max_projects: number;
  max_video_minutes: number;
  features: string[];
  is_active?: boolean;
  sort_order?: number;
}

export interface LandingClip {
  id: string;
  title: string;
  description: string;
  category: string;
  aspect_ratio: string;
  duration_seconds?: number | null;
  views_label: string;
  is_featured: boolean;
  is_published?: boolean;
  sort_order: number;
  video_url: string;
  thumbnail_url?: string | null;
  source_project_id?: string | null;
  created_at?: string | null;
}

export interface SiteSettings {
  hero_badge: string;
  hero_title: string;
  hero_subtitle: string;
  cta_primary_text: string;
  allow_signups: boolean;
  maintenance_mode: boolean;
  payment_instructions: string;
  support_email: string;
}

export interface PublicLandingData {
  site: SiteSettings;
  plans: SubscriptionPlan[];
  showcase_clips: LandingClip[];
  google_oauth_enabled: boolean;
}

export interface AdminUserRow {
  id: string;
  email: string;
  full_name: string;
  auth_provider: string;
  is_admin: boolean;
  is_protected_admin?: boolean;
  is_active: boolean;
  project_count: number;
  last_login_at?: string | null;
  created_at?: string | null;
  subscription?: {
    id: string;
    plan_id: string;
    plan_name: string;
    status: string;
    clips_used: number;
    clips_limit: number;
    payment_provider: string;
    current_period_end?: string | null;
    notes?: string | null;
  } | null;
}

export interface AdminAccountItem {
  email: string;
  is_protected: boolean;
  notes: string;
  added_by: string;
  has_signed_in: boolean;
  auth_provider: string;
  full_name: string;
  avatar_url?: string | null;
  last_login_at?: string | null;
  created_at?: string | null;
}

export interface AdminOverview {
  total_users: number;
  active_users: number;
  active_subscriptions: number;
  pending_subscriptions: number;
  total_projects: number;
  completed_render_jobs: number;
  showcase_clips: number;
  hw_encoder: string;
  google_oauth_enabled: boolean;
  stripe_enabled: boolean;
  tools: { name: string; present: boolean; version?: string }[];
}

export interface AdminRenderItem {
  job_id: string;
  project_id: string;
  project_name: string;
  clip_index: number;
  filename: string;
  created_at?: string | null;
}

export interface PromoCodeItem {
  id: string;
  code?: string;
  code_hint: string;
  plan_id: string;
  duration_days: number;
  max_uses: number;
  uses_count?: number;
  is_active?: boolean;
  expires_at?: string | null;
  created_at?: string | null;
}

export type EffectCategory =
  | "transitions"
  | "text_captions"
  | "camera_motion"
  | "speed_time"
  | "visual_fx"
  | "color_grade"
  | "motion_graphics"
  | "masks"
  | "social_engagement"
  | "audio_reactive";

export interface EffectParamSpec {
  name: string;
  label: string;
  type: "float" | "int" | "bool" | "string" | "color" | "select";
  default: unknown;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  options: string[];
  description: string;
}

export interface AiRuleSpec {
  allow_auto: boolean;
  requires_confirmation: boolean;
  suitable_profiles: string[];
  incompatible_profiles: string[];
  trigger_events: string[];
  conflicts_with: string[];
  min_intensity: number;
  max_intensity: number;
  max_per_clip: number;
  cost_tier: "low" | "medium" | "high";
}

export interface EffectDefinition {
  id: string;
  name: string;
  category: EffectCategory;
  description: string;
  version: string;
  min_duration: number;
  max_duration: number;
  default_duration: number;
  preview_mode: "css_canvas" | "server_clip_preview" | "ass_overlay";
  render_backend: string;
  supports_keyframes: boolean;
  supports_direction: boolean;
  parameters: EffectParamSpec[];
  ai_rules: AiRuleSpec;
  tags: string[];
}

export interface ContentProfileSpec {
  id: string;
  name: string;
  description: string;
  edit_style: EditStyle;
  caption_preset: string;
  caption_animation: string;
  color_look: string;
  preferred_transitions: string[];
  zoom_behavior: string;
  max_effects_per_minute: number;
  use_sfx: boolean;
  use_progress_bar: boolean;
  use_lower_thirds: boolean;
  use_stat_counters: boolean;
  beat_sync: boolean;
  tighten_pauses: boolean;
  ending_behavior: string;
}

export type EasingType =
  | "linear"
  | "ease_in"
  | "ease_out"
  | "ease_in_out"
  | "hold"
  | "smooth"
  | "cubic_bezier";

export interface Keyframe {
  t: number;
  value: number;
  easing: EasingType;
  bezier?: [number, number, number, number];
}

export interface KeyframeTrack {
  id: string;
  property: string;
  keyframes: Keyframe[];
  loop_mode: "none" | "loop" | "pingpong";
  enabled: boolean;
}

export interface TimelineEffectEvent {
  id: string;
  effect_id: string;
  category: string;
  start: number;
  end: number;
  intensity: number;
  direction: string;
  params: Record<string, unknown>;
  keyframes: KeyframeTrack[];
  source: "ai" | "manual";
  reason: string;
  requires_confirmation: boolean;
  confirmed: boolean;
  enabled: boolean;
}

export interface ClipTimelinePlan {
  clip_id: string;
  profile_id: string;
  auto_detected_profile: string;
  profile_reason: string;
  color_look: string;
  transition_in: string;
  transition_out: string;
  transition_between_cuts: string;
  beat_markers: number[];
  bpm: number;
  events: TimelineEffectEvent[];
  keyframe_tracks: KeyframeTrack[];
  rejected_notes: string[];
  version: number;
}

export interface RetentionDiagnostics {
  hook_strength: number;
  pacing_score: number;
  payoff_strength: number;
  pause_ratio: number;
  audio_energy_score: number;
  loop_readiness: number;
  composite_retention: number;
  notes: string[];
}

export interface AudioAnalysisResult {
  duration: number;
  bpm: number;
  beats: number[];
  energy_peaks: number[];
  silence_ratio: number;
  dynamic_range: number;
  bass_heavy_times: number[];
}

export interface CharacterAppearance {
  t: number;
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
}

export interface CharacterProfile {
  id: string;
  name: string;
  thumbnail_url?: string | null;
  appearance_count: number;
  avg_x_ratio: number;
  first_seen: number;
  last_seen: number;
  sample_times: number[];
  appearances?: CharacterAppearance[];
  descriptor?: number[];
  selected: boolean;
}

export type TimelineRuleMode = "focus_character" | "group_all" | "keep_selected" | "center";
export type TimelineStabilityMode = "steady_lock" | "smooth_follow";
export type CharacterSmoothnessPreset = "ultra_steady" | "balanced" | "responsive";

export interface TimelineCharacterRule {
  id: string;
  start: number;
  end: number;
  character_id?: string | null;
  mode: TimelineRuleMode;
  stability_mode: TimelineStabilityMode;
}

export interface CharacterFocusPlan {
  characters: CharacterProfile[];
  selected_character_ids: string[];
  timeline_rules: TimelineCharacterRule[];
  filter_clips_by_selected: boolean;
  smoothness_preset: CharacterSmoothnessPreset;
  scanned_at?: string | null;
}

export interface DetectedFrameFace {
  x: number;
  y: number;
  width: number;
  height: number;
  x_ratio: number;
  y_ratio: number;
  w_ratio: number;
  h_ratio: number;
  confidence: number;
}

export interface FrameFacesResponse {
  t: number;
  frame_width: number;
  frame_height: number;
  faces: DetectedFrameFace[];
}

export interface PickFaceResponse {
  picked_character: CharacterProfile;
  matched_existing: boolean;
  plan: CharacterFocusPlan;
}

// ---------------------------------------------------------------------------
// Creator Studio No. 2 — AI Narration, 6 Neural Voices & Trending Edits
// ---------------------------------------------------------------------------
export type SupportedLanguage = "en" | "hi";
export type SourceSpeechLanguage = "auto" | "en" | "hi";
export type NarratorVoiceId =
  | "male_deep"
  | "male_hype"
  | "male_natural"
  | "male_british"
  | "female_story"
  | "female_warm";
export type TTSEngineChoice =
  | "auto"
  | "fish_audio"
  | "heygen_openrouter"
  | "kokoro_local"
  | "windows_local";

export interface Studio2EngineSpec {
  id: TTSEngineChoice;
  name: string;
  model_id: string;
  tagline: string;
  is_remote: boolean;
  configured: boolean;
  state: "configured" | "available" | "disabled" | "rate-limited" | "error" | "not checked";
}
export type NarrationStyle = "viral_storyteller" | "dramatic_doc" | "fast_recap" | "hot_take";
export type TransitionPack = "viral_max" | "story_cinematic" | "chaotic_memes" | "clean_recap";
export type CaptionAnimStyle = "bounce" | "pop" | "wiggle" | "glitch_reveal" | "pulse";
export type OriginalAudioMode = "duck_low" | "duck_medium" | "mute";

export interface NarratorVoiceSpec {
  id: NarratorVoiceId;
  name: string;
  gender: "male" | "female";
  tagline: string;
  sample_text: string;
  sample_text_hi?: string;
  available: boolean;
}

export interface NarrationBeat {
  id: string;
  order: number;
  role: "hook" | "setup" | "escalation" | "twist" | "payoff";
  narration_text: string;
  source_start: number;
  source_end: number;
  dialogue_context: string;
  visual_effect: "zoom_in" | "punch_in" | "slow_zoom" | "shake" | "flash_pop" | "none";
  transition_in:
    | "cut"
    | "whip_pan"
    | "zoom_punch"
    | "flash_tx"
    | "glitch_tx"
    | "slide_left"
    | "slide_right"
    | "cross_dissolve"
    | "spin";
}

export interface NarrationPlan {
  project_id: string;
  source_hash: string;
  title: string;
  hook_headline: string;
  style: NarrationStyle;
  language?: SupportedLanguage;
  voice_id: NarratorVoiceId;
  target_duration_sec: number;
  beats: NarrationBeat[];
  generator: string;
}

export interface NarratedRenderConfigPayload {
  plan?: NarrationPlan;
  voice_id: NarratorVoiceId;
  tts_provider?: TTSEngineChoice;
  language?: SupportedLanguage;
  voice_speed: number;
  original_audio_mode: OriginalAudioMode;
  platform: string;
  burn_captions?: boolean;
  caption_style: string;
  caption_animation: CaptionAnimStyle;
  caption_font_size?: number | null;
  transition_pack: TransitionPack;
  rapid_visual_cuts: boolean;
  motion_vfx: boolean;
  transition_sfx: boolean;
  burn_hook_headline: boolean;
  progress_bar: boolean;
  music_track?: string | null;
  quality_level: ExportQualityLevel;
  resolution_profile: ExportResolutionProfile;
  fps_mode: ExportFpsMode;
  video_codec: ExportVideoCodec;
}

// ---------------------------------------------------------------------------
// Face Trainer — Smart Annotation & Non-Degrading Model Fine-Tuning
// ---------------------------------------------------------------------------
export interface AnnotatedFaceBox {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
  source: "ai" | "manual";
  confidence: number;
  selected: boolean;
}

export interface FaceTrainerFrame {
  frame_id: string;
  t_sec: number;
  image_filename: string;
  frame_width: number;
  frame_height: number;
  priority_reason: string;
  annotated: boolean;
  no_faces: boolean;
  boxes: AnnotatedFaceBox[];
}

export interface FaceTrainerDataset {
  project_id: string;
  project_name: string;
  source_path: string;
  media_duration: number;
  sampling_mode: string;
  updated_at: string;
  frames: FaceTrainerFrame[];
}

export interface FaceAdapterMetrics {
  samples_frames: number;
  positive_boxes: number;
  negative_samples: number;
  val_frames: number;
  base_recall: number;
  base_precision: number;
  base_f1: number;
  tuned_recall: number;
  tuned_precision: number;
  tuned_f1: number;
  rescued_missed_faces: number;
  suppressed_false_positives: number;
  safety_gate_passed: boolean;
  promoted: boolean;
  message: string;
}

export interface FaceAdapterModel {
  version: string;
  version_hash: string;
  trained_at: string;
  rescue_score_threshold: number;
  accept_prob: number;
  metrics: FaceAdapterMetrics;
}

export interface FaceTrainerStatusResponse {
  adapter_active: boolean;
  adapter: FaceAdapterModel | null;
  datasets_count: number;
  total_frames: number;
  annotated_frames: number;
  total_positive_boxes: number;
  datasets: {
    project_id: string;
    project_name: string;
    media_duration: number;
    frames_count: number;
    annotated_count: number;
    updated_at: string;
  }[];
}

export interface FaceCompareBox {
  x: number;
  y: number;
  width: number;
  height: number;
  confidence: number;
  source: string;
}

export interface FaceFrameCompareResponse {
  frame_width: number;
  frame_height: number;
  adapter_active: boolean;
  adapter_version: string;
  base_boxes: FaceCompareBox[];
  tuned_boxes: FaceCompareBox[];
}

// ---------------------------------------------------------------------------
// Studio 3: Manhwa Story Studio
// ---------------------------------------------------------------------------

export type Studio3Mode = "auto" | "studio";
export type Studio3JobStatus =
  | "queued"
  | "fetching"
  | "processing"
  | "analyzing"
  | "scripting"
  | "voicing"
  | "rendering"
  | "done"
  | "failed"
  | "cancelled";

export type Studio3PresetId =
  | "recap_narrator"
  | "pov"
  | "villain"
  | "hype"
  | "emotional"
  | "comedy"
  | "mystery";

export type Studio3Language = "en" | "hi" | "hinglish";
export type Studio3AspectRatio = "9:16" | "1:1" | "16:9";

export interface Studio3SourceAttribution {
  title: string;
  chapter: string;
  link: string;
  creator: string;
}

export type Studio3PanelCategory =
  | "high_graphic"
  | "face_closeup"
  | "action_scene"
  | "dialogue"
  | "establishing"
  | "transition"
  | "blank_or_half_cut";

export interface Studio3PanelRecord {
  id: string;
  order: number;
  filename: string;
  raw_path: string;
  panel_path: string;
  cleaned_path?: string | null;
  source_url?: string | null;
  width: number;
  height: number;
  file_size_bytes: number;
  sha256: string;
  kept: boolean;
  is_hero: boolean;
  is_tall: boolean;
  confidence: number;
  notes: string;
  focal_x?: number;
  focal_y?: number;
  face_boxes?: { x: number; y: number; width: number; height: number }[];
  bubble_boxes?: { x: number; y: number; width: number; height: number }[];
  ocr_text?: string;
  ocr_raw_text?: string;
  ocr_blocks?: { text: string; bbox: number[]; conf: number }[];
  ocr_sfx_lines?: string[];
  ocr_status?: "pending" | "running" | "done" | "cached" | "failed";
  ignored?: boolean;
  is_strip_capture?: boolean;
  strip_y_start?: number | null;
  strip_y_end?: number | null;
  source_panel_ids?: string[];
  visual_score?: number;
  panel_category?: Studio3PanelCategory;
  has_clear_faces?: boolean;
  is_blank_or_cut?: boolean;
  is_promo_or_credit?: boolean;
  is_duplicate?: boolean;
  promo_reason?: string;
}

export interface Studio3FetchStats {
  strategy: string;
  adapter: string;
  candidates_found: number;
  filtered_ads_or_small: number;
  filtered_duplicates: number;
  kept_count: number;
  from_cache: boolean;
}

export interface Studio3Settings {
  mode: Studio3Mode;
  preset: Studio3PresetId;
  target_duration_sec: number;
  language: Studio3Language;
  voice_id: string;
  enable_voice?: boolean;
  voice_engine: string;
  voice_speed: number;
  voice_pitch_semitones: number;
  voice_mode: "single_narrator" | "multi_character";
  loop_ending: boolean;
  aspect_ratio: Studio3AspectRatio;
  preset_pack_id?: string;
  burn_captions?: boolean;
  enable_upscale: boolean;
  enable_bubble_removal: boolean;
  scraper_profile?: "auto" | "aggressive_scroll" | "conservative";
  previous_job_id?: string | null;
  series_continuity_hook?: string;
  custom_instruction: string;
}

export interface Studio3TrashedPanelRecord {
  panel: Studio3PanelRecord;
  original_index: number;
  deleted_at: string;
}

export interface Studio3Job {
  job_id: string;
  name: string;
  source_url?: string | null;
  source_attribution: Studio3SourceAttribution;
  status: Studio3JobStatus;
  progress: number;
  stage_message: string;
  error?: string | null;
  blocked_reason?: string | null;
  settings: Studio3Settings;
  fetch_stats?: Studio3FetchStats | null;
  panels_sliced?: boolean;
  has_analysis?: boolean;
  has_story?: boolean;
  has_script?: boolean;
  has_audio?: boolean;
  has_timeline?: boolean;
  has_render?: boolean;
  render_outputs?: Studio3RenderOutputs | null;
  panels: Studio3PanelRecord[];
  deleted_panels?: Studio3TrashedPanelRecord[];
  created_at: string;
  updated_at: string;
}

export interface Studio3Capabilities {
  presets: { id: Studio3PresetId; name: string; feel: string }[];
  models: {
    ocr: string;
    panel_vision: string;
    story_script: string;
    tts_primary: string;
    tts_secondary: string;
    word_timing: string;
    local_only: boolean;
  };
  dependencies: Record<string, boolean>;
  voices: NarratorVoiceSpec[];
}

export interface Studio3DialogueLine {
  speaker: string;
  line: string;
}

export interface Studio3PanelAnalysis {
  panel_id: string;
  text: Studio3DialogueLine[];
  action: string;
  emotion: string;
  importance: number;
  confidence: number;
  visual_quality: number;
  panel_category: Studio3PanelCategory;
  has_clear_faces: boolean;
  is_complete_panel: boolean;
  curation_reason: string;
  ocr_raw: string;
}

export interface Studio3AnalysisDocument {
  job_id: string;
  generator: string;
  model_used: string;
  analyzed_at: string;
  panels: Studio3PanelAnalysis[];
  filtered_panel_ids: string[];
  hero_panel_ids: string[];
}

export interface Studio3StoryCharacter {
  name: string;
  look: string;
  role: string;
  aliases: string[];
}

export interface Studio3StoryEvent {
  order: number;
  panel_ids: string[];
  summary: string;
  emotion: string;
}

export interface Studio3StorySummary {
  job_id: string;
  title: string;
  chapter: string;
  series_slug: string;
  summary: string;
  characters: Studio3StoryCharacter[];
  events: Studio3StoryEvent[];
  conflict: string;
  twist: string;
  cliffhanger: string;
  low_confidence_panels: string[];
  generator: string;
  updated_at: string;
}

export interface Studio3SeriesBible {
  series_slug: string;
  title: string;
  characters: Studio3StoryCharacter[];
  past_events: string[];
  pronunciation_dict?: Record<string, string>;
  updated_at: string;
}

export interface Studio3StoryResponse {
  analysis: Studio3AnalysisDocument | null;
  story: Studio3StorySummary | null;
  series_bible: Studio3SeriesBible | null;
}

export type Studio3ScriptBeatRole =
  | "hook"
  | "setup"
  | "escalation"
  | "twist"
  | "cliffhanger"
  | "loop";

export interface Studio3ScriptWordTiming {
  text: string;
  start: number;
  end: number;
}

export interface Studio3ScriptBeat {
  id: string;
  order: number;
  role: Studio3ScriptBeatRole;
  text: string;
  panel_ids: string[];
  speaker: string;
  voice_id?: string | null;
  emotion: string;
  pause_after_sec: number;
  audio_path?: string | null;
  audio_duration: number;
  word_timings: Studio3ScriptWordTiming[];
  timing_kind: string;
  tts_provider: string;
}

export interface Studio3NarrationScript {
  job_id: string;
  preset: Studio3PresetId;
  language: Studio3Language;
  target_duration_sec: number;
  custom_instruction: string;
  loop_ending: boolean;
  part_index: number;
  total_parts: number;
  hook_options: string[];
  selected_hook_index: number;
  lines: Studio3ScriptBeat[];
  voice_mode: "single_narrator" | "multi_character";
  character_voices: Record<string, string>;
  pronunciation_dict: Record<string, string>;
  voice_id: string;
  enable_voice?: boolean;
  voice_engine: string;
  voice_speed: number;
  voice_pitch_semitones: number;
  preview_audio_path?: string | null;
  total_audio_duration: number;
  generator: string;
  updated_at: string;
}

export interface Studio3VoiceSpec extends NarratorVoiceSpec {
  supported_languages: Studio3Language[];
}

export type Studio3MotionEffect =
  | "ken_burns"
  | "zoom_in"
  | "zoom_out"
  | "punch_zoom"
  | "crash_zoom"
  | "zoom_out_reveal"
  | "pan_vertical"
  | "pan_down"
  | "pan_up"
  | "pan_lr"
  | "diagonal"
  | "orbit"
  | "handheld"
  | "pulse_zoom"
  | "whip_pan_motion"
  | "dolly_zoom"
  | "bounce"
  | "pop_in"
  | "shake"
  | "slight_rotate"
  | "parallax_25d"
  | "static";

export type Studio3TransitionEffect =
  | "cut"
  | "fade"
  | "fade_fast"
  | "fade_slow"
  | "fade_grays"
  | "cross_dissolve"
  | "blur_dissolve"
  | "morph_cross"
  | "dip_black"
  | "dip_white"
  | "flash"
  | "whip_pan"
  | "zoom_in"
  | "zoom_out"
  | "zoom_punch"
  | "zoom_through"
  | "slide"
  | "slide_right"
  | "slide_up"
  | "slide_down"
  | "push_left"
  | "push_right"
  | "cover_reveal"
  | "reveal_left"
  | "circle_wipe"
  | "circle_close"
  | "spin"
  | "glitch"
  | "slash_wipe"
  | "sword_slash"
  | "diag_wipe"
  | "rgb_split"
  | "split_open"
  | "curtain"
  | "blinds"
  | "pixel_dissolve"
  | "shatter_tx"
  | "ink_wipe"
  | "page_turn"
  | "film_burn"
  | "light_leak"
  | "shake_cut"
  | "squeeze_h"
  | "wind_left"
  | "ripple_tx";

export type Studio3VfxOverlay =
  | "none"
  | "speed_lines"
  | "focus_lines"
  | "impact_frame"
  | "particles"
  | "sparkles"
  | "embers"
  | "rain"
  | "glow"
  | "vignette"
  | "film_grain"
  | "light_leak"
  | "chroma_aberration"
  | "scanlines"
  | "letterbox"
  | "flicker"
  | "glitch_rgb"
  | "bw_to_color";

export type Studio3CaptionStyleMode =
  | "none"
  | "default"
  | "word_pop"
  | "chunk_2_4"
  | "karaoke"
  | "karaoke_yellow"
  | "karaoke_green"
  | "typewriter"
  | "impact_shake"
  | "character_color"
  | "tiktok_pop"
  | "fire_gradient"
  | "retro_arcade"
  | "hormozi"
  | "hormozi_pill"
  | "mrbeast"
  | "beast_slam"
  | "neon_cyber"
  | "neon_lime"
  | "glass_box"
  | "serif_editorial"
  | "creator_mint"
  | "bold_hook"
  | "podcast"
  | "minimal"
  | "clean_white";

export interface Studio3CaptionRenderConfig {
  style: Studio3CaptionStyleMode;
  font_name: string;
  font_size: number;
  primary_color: string;
  highlight_color: string;
  outline_color: string;
  outline_width: number;
  shadow: number;
  position: "bottom_safe" | "middle" | "top_safe";
  emojis: boolean;
  uppercase: boolean;
  keyword_emphasis: boolean;
  character_colors: Record<string, string>;
}

export interface Studio3TimelinePanelClip {
  id: string;
  panel_id: string;
  beat_id: string;
  speaker: string;
  start: number;
  duration: number;
  motion: Studio3MotionEffect;
  transition_in: Studio3TransitionEffect;
  vfx: Studio3VfxOverlay;
  focal_x: number;
  focal_y: number;
  is_tall: boolean;
}

export interface Studio3TimelineSfxCue {
  id: string;
  name: string;
  time: number;
  volume: number;
  emotion: string;
  license_source: string;
}

export interface Studio3TimelineMusicTrack {
  track_id: string;
  custom_path?: string | null;
  volume: number;
  auto_duck: boolean;
  beat_sync: boolean;
  bpm: number;
  license_source: string;
}

export interface Studio3TimelineEdit {
  job_id: string;
  preset_pack_id: string;
  aspect_ratio: Studio3AspectRatio;
  fps: number;
  duration: number;
  color_look: string;
  global_vfx: Studio3VfxOverlay[];
  parallax_25d: boolean;
  progress_bar: boolean;
  end_card_text: string;
  caption_config: Studio3CaptionRenderConfig;
  clips: Studio3TimelinePanelClip[];
  sfx_cues: Studio3TimelineSfxCue[];
  music: Studio3TimelineMusicTrack;
  updated_at: string;
}

export interface Studio3PresetPack {
  id: string;
  name: string;
  description: string;
  is_custom: boolean;
  caption_style: Studio3CaptionStyleMode;
  caption_position: "bottom_safe" | "middle" | "top_safe";
  highlight_color: string;
  motion_palette: Studio3MotionEffect[];
  transition_palette: Studio3TransitionEffect[];
  vfx_overlays: Studio3VfxOverlay[];
  color_look: string;
  music_mood: string;
  music_volume: number;
  sfx_enabled: boolean;
  beat_sync: boolean;
}

export interface Studio3RetentionWarning {
  code: string;
  severity: "info" | "warn";
  message: string;
  time_sec?: number | null;
  panel_id?: string | null;
}

export interface Studio3PostPack {
  title_options: string[];
  description: string;
  hashtags: string[];
  pinned_comment: string;
  attribution_line: string;
  post_txt: string;
}

export interface Studio3RenderOutputs {
  preview_mp4?: string | null;
  final_mp4?: string | null;
  hook_variants: { hook_index: number; hook_text: string; mp4_path: string; duration: number }[];
  cover_path?: string | null;
  post_txt_path?: string | null;
  ass_path?: string | null;
  srt_path?: string | null;
  post_pack?: Studio3PostPack | null;
  retention_warnings: Studio3RetentionWarning[];
  duration: number;
  width: number;
  height: number;
  fps: number;
  encoder: string;
  audio_lufs_target: number;
  rendered_at: string;
}

export interface Studio3BatchQueueItem {
  id: string;
  url: string;
  job_id?: string | null;
  preset: Studio3PresetId;
  preset_pack_id: string;
  language: Studio3Language;
  target_duration_sec: number;
  auto_render: boolean;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  message: string;
  created_at: string;
}

export interface Studio3PerformanceEntry {
  id: string;
  job_id: string;
  title: string;
  preset: Studio3PresetId;
  preset_pack_id: string;
  hook_text: string;
  views: number;
  avg_watch_sec: number;
  retention_pct: number;
  likes: number;
  notes: string;
  logged_at: string;
}

export type PickerFitMode = "fit_width" | "contain_blur" | "cover" | "pan_down";
export type PickerEffectMode = "none" | "zoom_in" | "zoom_out" | "pop" | "fade" | "shake";

export interface PickerSelectionItem {
  panel_id: string;
  order: number;
  fit_mode: PickerFitMode;
  effect: PickerEffectMode;
  transition_in: Studio3TransitionEffect;
  min_duration_s: number;
  is_silent: boolean;
  narration_text: string;
  caption_text?: string;
  voice_override?: string | null;
  emotion?: string;
  speaker_name?: string;
  speaker_role?: string;
  voice_direction?: string;
  audio_path?: string | null;
  audio_duration_s: number;
  word_timings: Studio3ScriptWordTiming[];
  timing_kind?: string;
  tts_provider?: string;
}

export interface PickerSelectionDocument {
  job_id: string;
  tone: Studio3PresetId;
  language: Studio3Language;
  words_per_panel: number;
  allow_spoilers: boolean;
  include_sfx_ocr: boolean;
  character_names?: string;
  custom_instruction?: string;
  voice_id: string;
  enable_voice?: boolean;
  voice_engine: string;
  voice_speed: number;
  voice_pitch_semitones: number;
  pronunciation_dict?: Record<string, string>;
  outro_text?: string;
  burn_captions?: boolean;
  caption_style: Studio3CaptionStyleMode;
  caption_font_name?: string;
  caption_font_size?: number | null;
  caption_position?: "bottom_safe" | "middle" | "top_safe";
  music_track: string;
  color_look: string;
  enable_sfx: boolean;
  speed_lines: boolean;
  hook_text: string;
  watermark_text?: string;
  progress_bar?: boolean;
  auto_scroll_next: boolean;
  items: PickerSelectionItem[];
  updated_at: string;
}

export interface PickerPanelsResponse {
  job_id: string;
  panels: Studio3PanelRecord[];
  ocr_done: number;
  ocr_total: number;
  ocr_running: boolean;
  selection: PickerSelectionDocument;
  estimated_duration_s: number;
  slots: { start_s: number; duration_s: number }[];
}

export interface StripRawSlice {
  panel_id: string;
  order: number;
  y_start: number;
  y_end: number;
  width: number;
  height: number;
  ocr_text: string;
  ocr_status: "pending" | "running" | "done" | "cached" | "failed";
}

export interface StripTileInfo {
  filename: string;
  y_start: number;
  y_end: number;
  width: number;
  height: number;
}

export interface StripManifest {
  job_id: string;
  canonical_width: number;
  total_height: number;
  raw_slices: StripRawSlice[];
  tiles: StripTileInfo[];
  built_at: string;
}
