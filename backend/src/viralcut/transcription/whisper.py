"""faster-whisper wrapper producing ViralCut transcript schemas.

This module isolates all ``faster-whisper``/``ctranslate2`` usage so the rest of
the pipeline depends only on the shared :class:`~viralcut.core.schemas.Transcript`
type. Key behaviours:

* VAD filtering and word timestamps are enabled.
* Language auto-detection by default (supports EN/HI/Hinglish); an explicit
  ``VIRALCUT_DEFAULT_LANGUAGE`` overrides detection.
* CPU by default with a sensible ``compute_type``; CUDA is used when available
  and requested.
* Model weights are downloaded on first use into a configurable cache directory
  under the app cache (never the repository). See the backend README.

The conversion helpers operate on duck-typed segment/word objects so they can be
unit-tested with lightweight stand-ins (no model download, no inference).
"""

from __future__ import annotations

import gc
import os
import re
import shutil
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol, TypeVar

from viralcut.core.config import Settings
from viralcut.core.exceptions import TranscriptionError
from viralcut.core.logging import get_logger
from viralcut.core.languages import contains_devanagari, normalize_language_code
from viralcut.core.resources import (
    configure_compute_env,
    configure_linux_cuda_libs,
    get_cpu_thread_budget,
    low_priority_worker_context,
)
from viralcut.core.schemas import Transcript, TranscriptSegment, TranscriptWord
from viralcut.ingest.downloader import activate_os_trust_store

__all__ = [
    "WhisperConfig",
    "WhisperModelFactory",
    "build_transcript",
    "load_whisper_model",
    "resolve_device_and_compute_type",
    "transcribe_audio",
]

_logger = get_logger("transcription.whisper")

#: Transient network failures (dropped connections) worth a bounded retry.
_TRANSIENT_NETWORK_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    TimeoutError,
    OSError,
)
try:  # httpx is a declared dependency but may be absent in minimal installs.
    import httpx as _httpx

    _TRANSIENT_NETWORK_ERRORS = (
        *_TRANSIENT_NETWORK_ERRORS,
        _httpx.RemoteProtocolError,
        _httpx.ConnectError,
        _httpx.ReadError,
        _httpx.ReadTimeout,
        _httpx.ConnectTimeout,
    )
    del _httpx
except Exception:  # pragma: no cover - optional import guard
    pass

_T = TypeVar("_T")


class _WordLike(Protocol):
    word: str
    start: float
    end: float
    probability: float


class _SegmentLike(Protocol):
    start: float
    end: float
    text: str
    words: list[_WordLike] | None


@dataclass(frozen=True)
class WhisperConfig:
    """Resolved faster-whisper configuration."""

    model: str
    device: str = "cpu"
    compute_type: str = "int8"
    language: str | None = None
    model_dir: Path | None = None
    vad_filter: bool = True
    word_timestamps: bool = True
    beam_size: int = 5
    condition_on_previous_text: bool = True
    #: Explicit Hugging Face repo id overriding the shorthand ``model`` name.
    model_id: str | None = None
    #: When true, load cached weights only and never touch the network.
    local_files_only: bool = False
    #: Optional PEM CA bundle enabling TLS verification of the weight download.
    ca_bundle: Path | None = None
    #: Number of extra attempts for transient network failures while loading.
    download_retries: int = 3
    #: Cap CPU threads used by CTranslate2/faster-whisper (None => auto safe budget).
    cpu_threads: int | None = None

    @property
    def model_source(self) -> str:
        """The value handed to ``WhisperModel`` (explicit repo id or shorthand)."""
        return self.model_id or self.model

    @classmethod
    def from_settings(cls, settings: Settings) -> WhisperConfig:
        """Build a config from application settings, resolving device/compute."""
        device, compute_type = resolve_device_and_compute_type(
            settings.whisper_device, settings.whisper_compute_type
        )
        language = settings.default_language
        norm_lang = normalize_language_code(language, allow_auto=True, default="auto")
        normalised_language = None if norm_lang == "auto" else norm_lang
        return cls(
            model=settings.whisper_model_size,
            device=device,
            compute_type=compute_type,
            language=normalised_language,
            model_dir=settings.resolved_whisper_model_dir(),
            beam_size=2 if device == "cpu" else 5,
            model_id=settings.whisper_model_id,
            local_files_only=settings.whisper_local_files_only,
            ca_bundle=settings.ytdlp_ca_bundle,
            cpu_threads=get_cpu_thread_budget(getattr(settings, "cpu_threads", 0) or None),
        )


def _cuda_available() -> bool:
    """Return whether ctranslate2 reports at least one CUDA device."""
    configure_linux_cuda_libs()
    try:
        import ctranslate2
    except Exception:  # pragma: no cover - optional at runtime
        return False
    try:
        return bool(ctranslate2.get_cuda_device_count() > 0)
    except Exception:  # pragma: no cover - driver/runtime issues
        return False


def resolve_device_and_compute_type(
    device: str, compute_type: str
) -> tuple[str, str]:
    """Resolve ``auto`` device/compute_type to concrete values.

    ``auto`` device picks CUDA when available, else CPU. ``auto`` compute_type
    picks ``float16`` for CUDA and ``int8`` for CPU (fast + low memory).
    """
    resolved_device = device
    if device == "auto":
        resolved_device = "cuda" if _cuda_available() else "cpu"

    resolved_compute = compute_type
    if compute_type == "auto":
        resolved_compute = "float16" if resolved_device == "cuda" else "int8"
    return resolved_device, resolved_compute


class WhisperModelFactory(Protocol):
    """Callable that constructs a WhisperModel-like object (injectable)."""

    def __call__(self, config: WhisperConfig) -> Any:  # pragma: no cover - protocol
        ...


def _extract_hf_repo_id(value: str) -> str | None:
    """Return ``owner/name`` when ``value`` is a Hugging Face repo id."""
    candidate = value.strip().rstrip("/")
    for prefix in ("https://huggingface.co/", "http://huggingface.co/", "hf.co/"):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix) :]
            break
    parts = [segment for segment in candidate.split("/") if segment]
    if len(parts) == 2 and all(re.fullmatch(r"[\w.\-]+", segment) for segment in parts):
        return f"{parts[0]}/{parts[1]}"
    return None


def _resolve_repo_id(model_source: str) -> str:
    """Resolve a shorthand size name to faster-whisper's canonical HF repo id."""
    return _extract_hf_repo_id(model_source) or f"Systran/faster-whisper-{model_source}"


#: Files that must exist in a snapshot for cached faster-whisper weights to be
#: usable: ``config.json`` (architecture) and ``model.bin`` (weights). A snapshot
#: missing either is the result of an interrupted download.
_REQUIRED_CACHE_FILES: tuple[str, ...] = ("config.json", "model.bin")


def _cache_repo_dir(model_source: str, model_dir: Path) -> Path:
    """Return the huggingface_hub cache directory for ``model_source``.

    huggingface_hub caches each repo as ``models--<owner>--<name>``.
    """
    hub_name = "models--" + _resolve_repo_id(model_source).replace("/", "--")
    return model_dir / hub_name


def _snapshot_dirs(model_source: str, model_dir: Path) -> list[Path]:
    """Return the snapshot directories cached for ``model_source``."""
    snapshots = _cache_repo_dir(model_source, model_dir) / "snapshots"
    if not snapshots.is_dir():
        return []
    return [path for path in snapshots.iterdir() if path.is_dir()]


def _snapshot_is_complete(snapshot: Path) -> bool:
    """Return whether ``snapshot`` contains every required model file."""
    return all((snapshot / name).is_file() for name in _REQUIRED_CACHE_FILES)


def _is_cached_model(model_source: str, model_dir: Path) -> bool:
    """Detect *usable* (complete) cached weights for ``model_source``.

    A snapshot missing required files (e.g. ``config.json`` after an interrupted
    download) is treated as not cached: it cannot be loaded offline and
    huggingface_hub refuses to reuse it.
    """
    if not model_dir.is_dir():
        return False
    return any(
        _snapshot_is_complete(snapshot)
        for snapshot in _snapshot_dirs(model_source, model_dir)
    )


def _has_incomplete_snapshot(model_source: str, model_dir: Path) -> bool:
    """Return whether any cached snapshot for ``model_source`` is partial."""
    return any(
        not _snapshot_is_complete(snapshot)
        for snapshot in _snapshot_dirs(model_source, model_dir)
    )


def _discard_incomplete_cache(model_source: str, model_dir: Path) -> bool:
    """Remove only incomplete snapshot dirs so complete siblings stay intact.

    An interrupted download can leave a half-written snapshot (e.g. ``model.bin``
    present but ``config.json`` missing). Removing just the incomplete snapshot
    directory forces a clean download without wiping intact cached snapshots.

    Returns ``True`` when at least one broken snapshot was found and removed.
    """
    incomplete = [
        snapshot
        for snapshot in _snapshot_dirs(model_source, model_dir)
        if not _snapshot_is_complete(snapshot)
    ]
    if not incomplete:
        return False
    removed = False
    for snapshot in incomplete:
        try:
            shutil.rmtree(snapshot)
            removed = True
            _logger.info(
                "Removed incomplete whisper snapshot at %s; a clean download will follow",
                snapshot,
            )
        except OSError as exc:  # pragma: no cover - filesystem races/permissions
            _logger.warning("Could not remove incomplete whisper snapshot %s: %s", snapshot, exc)
    # If no complete snapshot remains in the repo cache, remove the now-empty repo dir
    # so huggingface_hub starts cleanly from scratch.
    remaining_complete = [
        snapshot
        for snapshot in _snapshot_dirs(model_source, model_dir)
        if _snapshot_is_complete(snapshot)
    ]
    if removed and not remaining_complete:
        repo_dir = _cache_repo_dir(model_source, model_dir)
        try:
            shutil.rmtree(repo_dir)
        except OSError as exc:  # pragma: no cover - filesystem races/permissions
            _logger.warning("Could not remove empty whisper repo cache %s: %s", repo_dir, exc)
    return removed


def _retry_transient(
    action: Callable[[], _T],
    *,
    attempts: int,
    delay: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> _T:
    """Run ``action`` retrying transient network errors up to ``attempts`` times.

    TLS/certificate failures are *not* retried (retrying cannot fix a trust
    problem and only delays the actionable error).
    ``ssl.SSLError`` subclasses ``OSError``, so it is explicitly re-raised.
    """
    total = max(1, attempts)
    last_exc: BaseException | None = None
    for attempt in range(1, total + 1):
        try:
            return action()
        except ssl.SSLError:
            raise
        except _TRANSIENT_NETWORK_ERRORS as exc:
            # An incomplete cached snapshot (an OSError subclass) cannot be fixed
            # by retrying the identical call; surface it at once for classification.
            if _is_incomplete_snapshot_error(exc):
                raise
            last_exc = exc
            if attempt >= total:
                break
            wait = delay * attempt
            _logger.warning(
                "Transient error loading whisper model (attempt %d/%d): %s; retrying in %.1fs",
                attempt,
                total,
                exc,
                wait,
            )
            sleep(wait)
    assert last_exc is not None
    raise last_exc


def _configure_model_download_tls(config: WhisperConfig) -> None:
    """Make the Hugging Face weight download trust the correct certificate roots.

    Precedence:

    1. An explicit ``config.ca_bundle`` (PEM) wins: export ``SSL_CERT_FILE`` and
       ``HF_HUB_CA_BUNDLE`` so httpx/huggingface_hub verify against it. This fixes
       corporate/AV TLS interception whose root CA is in no default store.
    2. Otherwise inject the OS trust store (``truststore``) so the OS's trusted
       roots (including an enterprise-installed root) are used -- without
       disabling verification.

    Environment overrides set by the user are preserved.
    """
    bundle = config.ca_bundle
    if bundle is not None and Path(bundle).is_file():
        bundle_str = str(bundle)
        os.environ.setdefault("SSL_CERT_FILE", bundle_str)
        os.environ.setdefault("HF_HUB_CA_BUNDLE", bundle_str)
        _logger.info("Verifying whisper weight download against CA bundle: %s", bundle_str)
        return
    if config.local_files_only:
        return
    activate_os_trust_store()


def load_whisper_model(config: WhisperConfig) -> Any:
    """Load a faster-whisper ``WhisperModel`` (downloads weights on first use).

    Weights are cached under ``config.model_dir`` when provided. TLS verification
    of the model download uses an explicit ``config.ca_bundle`` when set, else the
    OS trust store (when ``truststore`` is available) -- fixing
    ``CERTIFICATE_VERIFY_FAILED`` / untrusted-root failures behind
    TLS-intercepting proxies. Transient dropped connections are retried (a bounded
    number of times); a partially downloaded cache is cleared so a clean, complete
    download can succeed; and ``config.local_files_only`` forces a fully offline,
    cache-only load.

    Raises :class:`TranscriptionError` with an actionable message if the
    dependency is missing, the model is unavailable offline, or loading fails.
    """
    configure_linux_cuda_libs()
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # pragma: no cover - exercised via mocking
        raise TranscriptionError(
            "faster-whisper is not installed. Install backend deps: "
            'pip install -e ".[dev]"'
        ) from exc

    model_source = config.model_source
    local_files_only = config.local_files_only
    model_dir = config.model_dir

    # Configure TLS once for the weight download (explicit CA bundle / OS store).
    _configure_model_download_tls(config)

    # Pre-flight: an interrupted download can leave a half-written snapshot that
    # huggingface_hub reports as "incomplete" and refuses to fill. Clear it up
    # front (only when the network is allowed) so the upcoming construct is a
    # clean download rather than a doomed cache hit. Complete caches are kept.
    if model_dir is not None and not local_files_only:
        _discard_incomplete_cache(model_source, model_dir)

    kwargs: dict[str, Any] = {
        "device": config.device,
        "compute_type": config.compute_type,
        "local_files_only": local_files_only,
    }
    if config.device == "cpu":
        budget = configure_compute_env(config.cpu_threads)
        kwargs["cpu_threads"] = budget
        kwargs["num_workers"] = 1
    if model_dir is not None:
        model_dir.mkdir(parents=True, exist_ok=True)
        kwargs["download_root"] = str(model_dir)

    _logger.info(
        "Loading whisper model '%s' (device=%s, compute_type=%s, dir=%s, offline=%s)",
        model_source,
        config.device,
        config.compute_type,
        model_dir,
        local_files_only,
    )

    def _construct() -> Any:
        return WhisperModel(model_source, **kwargs)

    try:
        return _retry_transient(_construct, attempts=config.download_retries)
    except Exception as exc:
        # An incomplete cached snapshot is classified FIRST: it is an OSError
        # subclass and its message may embed the underlying transport error
        # (e.g. a TLS "not trusted by the trust provider" note), either of which
        # would otherwise let the SSL/transient heuristics mask the real cause.
        if (
            _is_incomplete_snapshot_error(exc)
            and model_dir is not None
            and not local_files_only
        ):
            # A half-written cache blocks (re)downloading; clear it and retry once.
            if _discard_incomplete_cache(model_source, model_dir):
                _logger.warning(
                    "Retrying whisper download after clearing an incomplete cache: %s", exc
                )
                try:
                    return WhisperModel(model_source, **kwargs)
                except Exception as retry_exc:  # pragma: no cover - network issues
                    raise TranscriptionError(
                        _incomplete_hint(model_source, config, retry_exc)
                    ) from retry_exc
            raise TranscriptionError(_incomplete_hint(model_source, config, exc)) from exc

        # TLS verification failures must be checked before transient errors:
        # ssl.SSLError is an OSError subclass and would otherwise be misreported.
        if _is_probable_ssl_error(exc):
            raise TranscriptionError(_ssl_hint(model_source, exc)) from exc

        if isinstance(exc, _TRANSIENT_NETWORK_ERRORS) or _is_probable_not_found(exc):
            # Resilience: if *complete* weights are already cached, retry fully
            # offline instead of failing on a transient/lost connection.
            if (
                not local_files_only
                and model_dir is not None
                and _is_cached_model(model_source, model_dir)
            ):
                _logger.warning(
                    "Model download failed (%s); cached weights found, retrying offline",
                    exc,
                )
                try:
                    return WhisperModel(model_source, **{**kwargs, "local_files_only": True})
                except Exception as offline_exc:  # pragma: no cover - cache issues
                    raise TranscriptionError(
                        _offline_hint(model_source, config, offline_exc)
                    ) from offline_exc
            raise TranscriptionError(_offline_hint(model_source, config, exc)) from exc

        raise TranscriptionError(
            f"Failed to load whisper model '{model_source}': {exc}"
        ) from exc


def _is_probable_ssl_error(exc: BaseException) -> bool:
    """Detect TLS certificate verification failures (precise, low false-positive)."""
    if isinstance(exc, ssl.SSLError):
        return True
    text = f"{exc}".lower()
    return any(
        marker in text
        for marker in (
            "certificate_verify_failed",
            "certificate verify failed",
            "[ssl:",
            "sslcertverificationerror",
            "self signed certificate",
            "not trusted by the trust provider",
            "certificate chain processed",
            "unable to get local issuer certificate",
            "certverify",
        )
    )


def _is_incomplete_snapshot_error(exc: BaseException) -> bool:
    """Detect huggingface_hub's "cached snapshot is incomplete" failures.

    Matches by *type name* (``IncompleteSnapshotError``) as well as by message
    text: the exception is raised by ``huggingface_hub`` transitively through
    ``faster_whisper``, so a hard dependency on that library is avoided here.
    """
    if any(cls.__name__ == "IncompleteSnapshotError" for cls in type(exc).__mro__):
        return True
    text = f"{exc}".lower()
    return "is incomplete" in text or ("snapshot" in text and "missing" in text)


def _is_probable_not_found(exc: BaseException) -> bool:
    text = f"{exc}".lower()
    return any(
        marker in text
        for marker in (
            "localentrynotfounderror",
            "cannot find",
            "not found",
            "entrynotfound",
            "offline",
        )
    )


def _ssl_hint(model_source: str, exc: BaseException) -> str:
    """Actionable message for TLS verification failures on the weight download."""
    return (
        f"TLS certificate verification failed while downloading whisper model "
        f"'{model_source}': {exc}. The proxy/antivirus root CA is not trusted. Set "
        f"VIRALCUT_YTDLP_CA_BUNDLE to your corporate/proxy root CA (PEM) so the "
        f"download can verify it, or install the 'truststore' package so the OS "
        f"certificate store is used."
    )


def _incomplete_hint(
    model_source: str, config: WhisperConfig, exc: BaseException
) -> str:
    """Actionable message when a partial model cache blocks loading."""
    cache_dir = config.model_dir or "(default HF cache)"
    return (
        f"Whisper model '{model_source}' has an incomplete cache under {cache_dir}: "
        f"{exc}. The partial download was cleared; re-run with network access to "
        f"download the missing files, or point VIRALCUT_WHISPER_MODEL_DIR at a "
        f"complete cache and set VIRALCUT_WHISPER_LOCAL_FILES_ONLY=true."
    )


def _offline_hint(
    model_source: str, config: WhisperConfig, exc: BaseException
) -> str:
    cache_dir = config.model_dir or "(default HF cache)"
    return (
        f"Failed to load whisper model '{model_source}' while downloading weights: {exc}. "
        f"Check network connectivity, or pre-download the weights and run fully "
        f"offline (set VIRALCUT_WHISPER_LOCAL_FILES_ONLY=true with the model cached "
        f"under {cache_dir})."
    )


def _coerce_word(word: Any) -> TranscriptWord | None:
    text = getattr(word, "word", None)
    if text is None and isinstance(word, dict):
        text = word.get("word") or word.get("text")
    start = getattr(word, "start", None)
    end = getattr(word, "end", None)
    probability = getattr(word, "probability", None)
    if isinstance(word, dict):
        start = word.get("start", start)
        end = word.get("end", end)
        probability = word.get("probability", probability)
    if text is None or start is None or end is None:
        return None
    clean_text = str(text).strip()
    if not clean_text:
        return None
    w_start = max(0.0, float(start))
    w_end = max(w_start, float(end))
    conf = None
    if probability is not None:
        conf = max(0.0, min(1.0, float(probability)))
    return TranscriptWord(
        text=clean_text,
        start=w_start,
        end=w_end,
        confidence=conf,
    )


def build_transcript(
    segments: list[Any],
    *,
    language: str,
    model: str | None = None,
    version: str | None = None,
    source_hash: str | None = None,
) -> Transcript:
    """Convert faster-whisper segments into a :class:`Transcript`.

    Accepts any object exposing ``start``/``end``/``text`` and optionally
    ``words`` (each with ``word``/``start``/``end``/``probability``). Blank
    segments are skipped; word timing is normalised so ``end >= start``.
    """
    transcript_segments: list[TranscriptSegment] = []
    for raw in segments:
        text = str(getattr(raw, "text", "") or "").strip()
        if isinstance(raw, dict):
            text = str(raw.get("text", "")).strip()
        if not text:
            continue
        start = float(getattr(raw, "start", 0.0) or 0.0)
        end = float(getattr(raw, "end", start) or start)
        if end < start:
            end = start

        raw_words = getattr(raw, "words", None)
        if isinstance(raw, dict):
            raw_words = raw.get("words", raw_words)
        words: list[TranscriptWord] = []
        for word in raw_words or []:
            converted = _coerce_word(word)
            if converted is not None:
                if converted.end < converted.start:
                    converted = converted.model_copy(update={"end": converted.start})
                words.append(converted)

        transcript_segments.append(
            TranscriptSegment(
                id=len(transcript_segments),
                start=start,
                end=end,
                text=text,
                words=words,
            )
        )

    return Transcript(
        language=language or "unknown",
        segments=transcript_segments,
        model=model,
        version=version,
        source_hash=source_hash,
    )


def _default_model_factory(config: WhisperConfig) -> Any:  # pragma: no cover - IO
    return load_whisper_model(config)


def _decode_pcm16_wav_fallback(target: Path) -> Any | None:
    """Decode a 16 kHz 16-bit PCM WAV via stdlib ``wave`` + ``numpy`` (bypasses PyAV)."""
    if target.suffix.lower() != ".wav":
        return None
    try:
        import wave
        import numpy as np

        with wave.open(str(target), "rb") as wf:
            if wf.getsampwidth() != 2 or wf.getframerate() != 16000:
                return None
            channels = wf.getnchannels()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        return np.ascontiguousarray(samples, dtype=np.float32)
    except Exception:
        return None


def _run_transcribe_with_pyav_fallback(
    model: Any,
    target: Path,
    audio_input: Any,
    tx_kwargs: dict[str, Any],
) -> tuple[list[Any], Any, Any]:
    """Run ``model.transcribe``, falling back to stdlib WAV decode if PyAV lacks ``metadata_errors``."""
    try:
        segments, info = model.transcribe(audio_input, **tx_kwargs)
        return list(segments), info, audio_input
    except TypeError as exc:
        if "metadata_errors" not in str(exc):
            raise
        wav_arr = _decode_pcm16_wav_fallback(target)
        if wav_arr is None:
            raise
        _logger.warning(
            "PyAV av.open() lacks metadata_errors support; decoded '%s' via stdlib wave fallback.",
            target.name,
        )
        segments, info = model.transcribe(wav_arr, **tx_kwargs)
        return list(segments), info, wav_arr


def _is_cuda_library_error(exc: BaseException) -> bool:
    """Detect missing/unloaded CUDA shared libraries (e.g. libcublas.so.12, libcudnn)."""
    text = f"{exc}".lower()
    return any(
        marker in text
        for marker in (
            "libcublas",
            "libcudnn",
            "libcudart",
            "cublas",
            "cudnn",
            "cuda driver",
            "no cuda-capable",
        )
    )


def transcribe_audio(
    audio_path: str | Path,
    config: WhisperConfig,
    *,
    source_hash: str | None = None,
    model_factory: WhisperModelFactory | None = None,
) -> Transcript:
    """Transcribe ``audio_path`` into a :class:`Transcript`.

    ``model_factory`` is injectable so tests can supply a stub model and avoid a
    slow/networked download. The model is run with VAD filtering and word
    timestamps enabled. Restricts output to English (``en``) and Hindi (``hi``)
    and steers Hindi audio cleanly into Devanagari script.
    """
    target = Path(audio_path)
    if not target.is_file():
        raise TranscriptionError(f"Audio file not found: {target}")

    factory = model_factory or _default_model_factory
    req_lang = normalize_language_code(config.language, allow_auto=True, default="auto")
    effective_lang = None if req_lang == "auto" else req_lang

    def _run_once(run_config: WhisperConfig) -> tuple[list[Any], Any]:
        model = None
        try:
            with low_priority_worker_context(low_priority=True):
                model = factory(run_config)
                tx_kwargs: dict[str, Any] = {
                    "language": effective_lang,
                    "vad_filter": run_config.vad_filter,
                    "word_timestamps": run_config.word_timestamps,
                    "beam_size": run_config.beam_size,
                    "condition_on_previous_text": run_config.condition_on_previous_text,
                }
                if effective_lang == "hi":
                    tx_kwargs["initial_prompt"] = (
                        "यह वीडियो हिन्दी संवाद में है। कृपया शुद्ध देवनागरी लिपि में स्पष्ट शब्द लिखें।"
                    )
                audio_arg: Any = str(target)
                segment_list, info, audio_arg = _run_transcribe_with_pyav_fallback(
                    model, target, audio_arg, tx_kwargs
                )

                raw_lang = str(getattr(info, "language", None) or "").strip().lower()
                sample_text = " ".join(str(getattr(s, "text", "") or "") for s in segment_list[:6])
                has_arabic = any("\u0600" <= ch <= "\u06ff" for ch in sample_text)
                if effective_lang is None and (raw_lang in {"ur", "urd", "urdu"} or has_arabic):
                    _logger.info(
                        "Detected Urdu/Arabic script in auto mode (lang=%s); re-transcribing as Hindi Devanagari",
                        raw_lang or "unknown",
                    )
                    tx_kwargs["language"] = "hi"
                    tx_kwargs["initial_prompt"] = (
                        "यह वीडियो हिन्दी संवाद में है। कृपया शुद्ध देवनागरी लिपि में स्पष्ट शब्द लिखें।"
                    )
                    segment_list, info, audio_arg = _run_transcribe_with_pyav_fallback(
                        model, target, audio_arg, tx_kwargs
                    )
                    raw_lang = "hi"
                return segment_list, info
        finally:
            del model
            gc.collect()

    try:
        segment_list, info = _run_once(config)
    except Exception as exc:
        if config.device == "cuda" and _is_cuda_library_error(exc):
            _logger.warning(
                "Whisper CUDA runtime failed (%s); falling back automatically to CPU int8 for '%s'",
                exc,
                target.name,
            )
            cpu_config = replace(
                config,
                device="cpu",
                compute_type="int8",
                beam_size=min(config.beam_size, 2),
            )
            try:
                segment_list, info = _run_once(cpu_config)
            except TranscriptionError:
                raise
            except Exception as cpu_exc:
                raise TranscriptionError(f"Transcription failed for '{target}': {cpu_exc}") from cpu_exc
        elif isinstance(exc, TranscriptionError):
            raise
        else:  # pragma: no cover - inference failures
            raise TranscriptionError(f"Transcription failed for '{target}': {exc}") from exc

    sample_after = " ".join(str(getattr(s, "text", "") or "") for s in segment_list[:6])
    raw_detected = str(getattr(info, "language", None) or effective_lang or "").strip().lower()
    detected_language = normalize_language_code(
        raw_detected,
        allow_auto=False,
        default="hi" if contains_devanagari(sample_after) else "en",
    )
    if detected_language not in {"en", "hi"}:
        detected_language = "hi" if contains_devanagari(sample_after) else "en"
    model_version = f"faster-whisper:{config.model}"
    return build_transcript(
        segment_list,
        language=str(detected_language),
        model=config.model,
        version=model_version,
        source_hash=source_hash,
    )
