"""Application configuration.

Settings are loaded from environment variables (prefix ``VIRALCUT_``) and an
optional ``.env`` file. No secrets are hardcoded; LLM credentials are optional
and default to an empty/local-only configuration.

The pipeline must be fully functional offline, hence ``local_only`` defaults to
``True``.
"""

from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import default_paths

Environment = Literal["development", "staging", "production", "test"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LLMProvider = Literal["none", "ollama", "openai-compatible", "openrouter", "groq"]
VisualProvider = Literal["none", "openrouter_nemotron"]
TTSProvider = Literal["fish_audio", "heygen_openrouter", "kokoro_local", "windows_local"]
TTSSecondaryProvider = Literal["fish_audio", "heygen_openrouter", "kokoro_local", "windows_local", "none"]


_REPO_ROOT_ENV = Path(__file__).resolve().parents[4] / ".env"


class Settings(BaseSettings):
    """Strongly-typed runtime settings.

    Values are read from ``VIRALCUT_*`` environment variables and, if present,
    from a ``.env`` file. Fields left as ``None`` fall back to per-OS defaults
    resolved in :mod:`viralcut.core.paths`.
    """

    model_config = SettingsConfigDict(
        env_prefix="VIRALCUT_",
        env_file=(str(_REPO_ROOT_ENV), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- General ---------------------------------------------------------
    app_name: str = "ViralCut AI"
    environment: Environment = "development"
    log_level: LogLevel = "INFO"

    #: When true, no data may be transmitted to remote providers.
    local_only: bool = True

    # --- Directories -----------------------------------------------------
    app_data_dir: Path | None = None
    cache_dir: Path | None = None
    temp_dir: Path | None = None
    log_dir: Path | None = None
    projects_dir: Path | None = None
    exports_dir: Path | None = None

    # --- Database --------------------------------------------------------
    database_url: str | None = None

    # --- FFmpeg (optional explicit overrides) ----------------------------
    #: Absolute paths to ``ffmpeg`` / ``ffprobe``. When unset the resolver
    #: checks PATH then the ``static-ffmpeg`` pip bundle.
    ffmpeg_path: Path | None = None
    ffprobe_path: Path | None = None

    # --- Transcription (consumed by later stages) ------------------------
    #: Transcription provider: "auto", "faster-whisper" (local), or "groq" (cloud).
    whisper_provider: Literal["auto", "faster-whisper", "groq"] = "faster-whisper"
    groq_whisper_model: str = "whisper-large-v3-turbo"
    #: faster-whisper model id or bundled size name (tiny/base/small/medium/large-v3).
    whisper_model_size: str = "small"
    whisper_device: Literal["auto", "cpu", "cuda"] = "auto"
    whisper_compute_type: str = "auto"
    #: Optional BCP-47-ish language code; ``auto`` enables language detection.
    default_language: str = "auto"
    #: Optional explicit model directory; defaults under the app cache dir.
    whisper_model_dir: Path | None = None
    #: Explicit Hugging Face repo id for pre-converted ctranslate2 weights.
    #: When set it overrides the shorthand size name so an air-gapped/offline
    #: copy (or a faster-converted repo) can be used.
    whisper_model_id: str | None = None
    #: When true, never reach the network while loading weights: load only if
    #: already cached under ``whisper_model_dir``. Use for air-gapped or
    #: unreliable-network installs (``VIRALCUT_WHISPER_LOCAL_FILES_ONLY``).
    whisper_local_files_only: bool = False

    # --- LLM provider (optional; local fallback always exists) -----------
    llm_provider: LLMProvider = "none"
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_timeout_seconds: float = 30.0
    #: Blend weight of LLM judgement when merging with rule scores (0..1).
    llm_weight: float = 0.45

    # --- OpenRouter provider (NVIDIA Nemotron 3.5 Super VL free, etc.) ---
    openrouter_api_key: str | None = None
    openrouter_model: str = "nvidia/nemotron-3.5-super-vl:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # --- Groq LPU provider (Whisper Turbo ASR + fast text LLM) -----------
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "llama-3.3-70b-versatile"

    # --- Cloud visual analysis (opt-in per project + privacy gate) -------
    visual_provider: VisualProvider = "openrouter_nemotron"
    visual_model: str = "nvidia/nemotron-3.5-super-vl:free"
    cloud_visual_enabled: bool = False
    cloud_visual_require_project_consent: bool = True
    visual_max_frames_per_request: int = 12
    visual_batch_size: int = 4
    visual_max_image_edge: int = 768
    visual_request_timeout_seconds: float = 90.0
    #: Feature-flagged candidate ranking signal weight (default 0.0 until evaluated).
    visual_ranking_weight: float = 0.0

    # --- Cloud & Local TTS orchestrator (Fish -> HeyGen -> Kokoro -> Win) --
    tts_primary: TTSProvider = "fish_audio"
    tts_fish_model: str = "s3-pro-free"
    tts_fish_openrouter_model: str = "fish-audio/s3-pro:free"
    tts_fish_base_url: str = "https://api.fish.audio/v1"
    fish_api_key: str | None = None
    tts_secondary: TTSSecondaryProvider = "heygen_openrouter"
    tts_heygen_model: str = "heygen/heygen-voice-1-turbo:free"
    tts_local_fallback: bool = True
    tts_cache_enabled: bool = True
    tts_request_timeout_seconds: float = 90.0

    # --- Diagnostics & Paid-Model Safety Lock ----------------------------
    provider_diagnostics: bool = False
    #: Must be explicitly True to allow paid model IDs (prevents accidental charges).
    allow_paid_models: bool = False

    # --- Candidate generation / ranking ----------------------------------
    #: Target number of final clips (blueprint default range 3-5).
    clip_count: int = 5
    #: Target duration for clips in seconds (e.g. 30, 45, 60, 90). If None, uses min/max.
    target_clip_duration: float | None = None
    #: Strictly enforce all clips stay < 60.0s (clamped <= 59.0s) for YouTube Shorts / Reels / TikTok.
    strict_under_1min: bool = False
    #: Prioritize & anchor clips around high-retention clickbait speech dialogues and distill hook captions.
    clickbait_hooks: bool = False
    #: Minimum acceptable clip duration in seconds.
    clip_min_duration: float = 15.0
    #: Target maximum clip duration in seconds (clamped below the 180s cap).
    clip_max_duration: float = 50.0
    #: Max temporal overlap between selected clips (fraction of shorter clip).
    clip_max_overlap_ratio: float = 0.25
    #: Token-overlap similarity above which clips are near-duplicates.
    clip_similarity_threshold: float = 0.6

    # --- URL ingestion (yt-dlp) ------------------------------------------
    #: Optional PEM CA bundle for yt-dlp TLS verification. Set when a corporate
    #: proxy/AV installs a root CA absent from Python's default trust store
    #: (fixes ``CERTIFICATE_VERIFY_FAILED`` "self signed certificate in
    #: certificate chain").
    ytdlp_ca_bundle: Path | None = None
    #: DANGER: when true, yt-dlp skips TLS certificate verification entirely.
    #: Last resort for machines where the intercepting root CA cannot be
    #: exported. Leave false (default) in production.
    ytdlp_insecure: bool = False

    # --- FX layer (see viralcut.fx) --------------------------------------
    #: Master toggle for resolving/rendering the FX layer.
    fx_enabled: bool = True
    #: Editing personality that seeds effect budgets: clean/punchy/cinematic/chaotic.
    fx_style: str = "clean"
    #: Base seed for the deterministic FX resolver (same seed -> same output).
    fx_seed: int = 0
    #: When true, an auto hook title may be placed at the clip start.
    hook_enabled: bool = True
    #: When true, the render stage tightens silence/filler words from each clip.
    fx_tighten_silence: bool = False
    #: Optional CC0/self-generated music bed path ('' / None => no music).
    fx_music_path: Path | None = None
    #: Optional directory of CC0/self-generated SFX samples.
    fx_sfx_dir: Path | None = None

    # --- Local job & hardware resource infrastructure --------------------
    #: Maximum renders allowed to run concurrently. Default 1 prevents multiple
    #: simultaneous FFmpeg + OpenCV jobs from saturating CPU/iGPU and freezing the PC.
    max_concurrent_renders: int = 1
    #: CPU thread cap for transcription/vision (0 = auto: 50% of cores, max 4).
    cpu_threads: int = 0
    #: FFmpeg CPU filter/fallback thread cap (0 = auto: matches cpu_threads budget).
    ffmpeg_threads: int = 0
    #: Enable GPU hardware video decoding (D3D11VA/DXVA2) when supported.
    ffmpeg_hwaccel: bool = True
    #: Prefer GPU hardware encoding (AMF/NVENC/QSV) across all quality tiers.
    prefer_gpu_encode: bool = True
    #: Run FFmpeg subprocesses and background AI workers at below-normal OS priority.
    low_priority_workers: bool = True
    #: Maximum execution attempts before a queued job is dead-lettered.
    job_max_attempts: int = 3
    #: Base delay (seconds) before retrying a failed job (exponential backoff).
    job_retry_backoff_seconds: float = 5.0
    #: When true, the API starts the lightweight in-process asyncio worker loop
    #: on boot. Opt-in (default False) so existing synchronous/BackgroundTasks
    #: behaviour and tests stay stable; the queue is fully usable without it
    #: (jobs can be claimed explicitly, e.g. by the CLI or a test client).
    worker_enabled: bool = False
    #: Poll interval (seconds) for the in-process worker loop.
    worker_poll_interval_seconds: float = 1.0
    #: Age threshold (seconds) before an un-heartbeated running job lock is reclaimed.
    job_stale_lock_seconds: float = 3600.0
    #: Maximum allowed size for an uploaded source video asset (4 GiB default).
    max_upload_bytes: int = 4 * 1024 * 1024 * 1024
    #: Prefer faster CPU presets (``veryfast``/``fast``) for constrained cloud CPUs.
    fast_cpu_encode: bool = False

    # --- SaaS Auth, Admin, Google OAuth & Optional Billing -----------------
    admin_email: str = "admin@clipcat.ai"
    admin_password: str | None = None
    admin_password_reset: bool = False
    admin_name: str = "ClipCat Admin"
    trusted_proxies: str = "127.0.0.1,::1"
    admin_google_emails: str = "casuallyjsc@gmail.com,jscofficially@gmail.com"
    session_secret: str | None = None
    session_ttl_hours: int = 168
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    public_app_url: str = "http://localhost:3000"
    cors_origin_regex: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: Any,
        env_settings: Any,
        dotenv_settings: Any,
        file_secret_settings: Any,
    ) -> tuple[Any, ...]:
        """Ignore repo root .env during offline pytest runs so real developer secrets never leak."""
        in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
        allow_live = os.environ.get("CLIPPY_LIVE_PROVIDER_TESTS", "").strip() == "1"
        explicit_env_file = getattr(dotenv_settings, "env_file", None)
        is_default_repo_env = explicit_env_file in ((str(_REPO_ROOT_ENV), ".env"), None)
        if in_pytest and not allow_live and is_default_repo_env:
            return (init_settings, env_settings, file_secret_settings)
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value

    @field_validator(
        "whisper_model_size",
        "whisper_model_id",
        "whisper_device",
        "whisper_compute_type",
        "default_language",
        mode="before",
    )
    @classmethod
    def _strip_whitespace(cls, value: object) -> object:
        """Trim stray whitespace (e.g. from ``set VAR=x && ...`` on cmd.exe)."""
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator(
        "app_data_dir",
        "cache_dir",
        "temp_dir",
        "log_dir",
        "projects_dir",
        "exports_dir",
        "ffmpeg_path",
        "ffprobe_path",
        "whisper_model_dir",
        "fx_music_path",
        "fx_sfx_dir",
        "ytdlp_ca_bundle",
        mode="before",
    )
    @classmethod
    def _expand_path(cls, value: object) -> object:
        if value in (None, ""):
            return None
        if isinstance(value, Path):
            return value.expanduser()
        return Path(str(value)).expanduser()

    @model_validator(mode="after")
    def _enforce_free_model_defaults(self) -> Settings:
        """Prevent accidental selection of paid provider models unless explicitly opted in."""
        if not self.allow_paid_models:
            if self.tts_fish_model.strip() == "s3-pro":
                raise ValueError(
                    "Paid Fish Audio model 's3-pro' is blocked by default; use 's3-pro-free' "
                    "or explicitly set VIRALCUT_ALLOW_PAID_MODELS=true."
                )
            if self.tts_fish_openrouter_model.strip() == "fish-audio/s3-pro":
                raise ValueError(
                    "Paid OpenRouter Fish Audio model 'fish-audio/s3-pro' is blocked by default; "
                    "use 'fish-audio/s3-pro:free' or set VIRALCUT_ALLOW_PAID_MODELS=true."
                )
            if self.tts_heygen_model.strip() == "heygen/heygen-voice-1-turbo":
                raise ValueError(
                    "Paid HeyGen model 'heygen/heygen-voice-1-turbo' is blocked by default; "
                    "use 'heygen/heygen-voice-1-turbo:free' or set VIRALCUT_ALLOW_PAID_MODELS=true."
                )
            if "nemotron" in (self.visual_model or "") and not (self.visual_model or "").strip().endswith(":free"):
                raise ValueError(
                    "Paid Nemotron visual model is blocked by default; use ':free' or set VIRALCUT_ALLOW_PAID_MODELS=true."
                )
            if (
                self.llm_provider == "openrouter"
                and "nemotron" in (self.openrouter_model or "")
                and not (self.openrouter_model or "").strip().endswith(":free")
            ):
                raise ValueError(
                    "Paid OpenRouter Nemotron model is blocked by default; use ':free' or set VIRALCUT_ALLOW_PAID_MODELS=true."
                )
        return self

    # ------------------------------------------------------------------
    # Resolved helpers
    # ------------------------------------------------------------------
    def resolved_openrouter_api_key(self) -> str | None:
        val = (self.openrouter_api_key or "").strip()
        if not val:
            val = os.environ.get("OPENROUTER_API_KEY", "").strip()
        return val or None

    def resolved_fish_api_key(self) -> str | None:
        val = (self.fish_api_key or "").strip()
        if not val:
            val = os.environ.get("FISH_API_KEY", "").strip()
        return val or None

    def resolved_groq_api_key(self) -> str | None:
        val = (self.groq_api_key or "").strip()
        if not val and self.llm_api_key and (
            self.llm_provider == "groq" or "groq" in (self.llm_base_url or "").lower()
        ):
            val = self.llm_api_key.strip()
        if not val:
            val = os.environ.get("GROQ_API_KEY", "").strip()
        return val or None
    def resolved_app_data_dir(self) -> Path:
        """Return the app data directory, applying the per-OS default."""
        return self.app_data_dir or default_paths().app_data_dir

    def resolved_cache_dir(self) -> Path:
        return self.cache_dir or default_paths().cache_dir

    def resolved_temp_dir(self) -> Path:
        return self.temp_dir or default_paths().temp_dir

    def resolved_log_dir(self) -> Path:
        return self.log_dir or default_paths().log_dir

    def resolved_projects_dir(self) -> Path:
        return self.projects_dir or default_paths().projects_dir

    def resolved_exports_dir(self) -> Path:
        return self.exports_dir or default_paths().exports_dir

    def resolved_whisper_model_dir(self) -> Path:
        """Return the model cache directory, defaulting under the app cache dir.

        Models are written to the app cache (never the repository) so weights
        are never committed and can be safely deleted to reclaim space.
        """
        return self.whisper_model_dir or (self.resolved_cache_dir() / "whisper")

    def resolved_database_url(self) -> str:
        """Return the SQLite URL, defaulting to a file in the app data dir."""
        if self.database_url:
            return self.database_url
        db_path = self.resolved_app_data_dir() / "viralcut.db"
        return f"sqlite:///{db_path.as_posix()}"

    def resolved_session_secret(self) -> str:
        """Return persistent high-entropy session signing secret."""
        if self.session_secret and len(self.session_secret.strip()) >= 16:
            return self.session_secret.strip()
        if self.environment == "production":
            raise RuntimeError(
                "VIRALCUT_SESSION_SECRET (at least 16 characters) must be explicitly set when environment='production'."
            )
        secret_file = self.resolved_app_data_dir() / ".session_secret"
        try:
            if secret_file.is_file():
                existing = secret_file.read_text(encoding="utf-8").strip()
                if len(existing) >= 32:
                    return existing
            secret_file.parent.mkdir(parents=True, exist_ok=True)
            generated = secrets.token_urlsafe(48)
            secret_file.write_text(generated, encoding="utf-8")
            try:
                os.chmod(secret_file, 0o600)
            except Exception:
                pass
            return generated
        except Exception:
            global _FALLBACK_SESSION_SECRET
            if _FALLBACK_SESSION_SECRET is None:
                _FALLBACK_SESSION_SECRET = secrets.token_urlsafe(48)
            return _FALLBACK_SESSION_SECRET


_FALLBACK_SESSION_SECRET: str | None = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached :class:`Settings` instance.

    The result is memoised so repeated calls are cheap. Tests that need a fresh
    instance should call :func:`Settings` directly or clear the cache with
    ``get_settings.cache_clear()``.
    """
    return Settings()


def reset_settings_cache() -> None:
    """Clear the memoised settings (primarily for tests)."""
    get_settings.cache_clear()
