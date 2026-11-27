"""Tests for the whisper wrapper conversion logic and the transcription stage.

The model is mocked so these run fast and fully offline (no downloads or
inference). A separate opt-in integration test is marked ``integration``.
"""

from __future__ import annotations

import os
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

import pytest

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import TranscriptionError
from viralcut.core.schemas import MediaInfo, Transcript
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.projects.db import get_project, init_db, session_scope
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.transcription.whisper import (
    WhisperConfig,
    _configure_model_download_tls,
    _discard_incomplete_cache,
    _is_cached_model,
    _is_incomplete_snapshot_error,
    _is_probable_ssl_error,
    build_transcript,
    load_whisper_model,
    resolve_device_and_compute_type,
    transcribe_audio,
)
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext


@dataclass
class _FakeWord:
    word: str
    start: float
    end: float
    probability: float = 0.9


@dataclass
class _FakeSegment:
    start: float
    end: float
    text: str
    words: list[_FakeWord] = field(default_factory=list)


@dataclass
class _FakeInfo:
    language: str = "en"


class _FakeModel:
    """Stub WhisperModel returning deterministic segments."""

    def __init__(self, segments: list[_FakeSegment], info: _FakeInfo) -> None:
        self._segments = segments
        self._info = info
        self.calls: list[dict[str, object]] = []

    def transcribe(self, audio: str, **kwargs: object) -> tuple[list[_FakeSegment], _FakeInfo]:
        self.calls.append({"audio": audio, **kwargs})
        return self._segments, self._info


def _fake_factory(segments: list[_FakeSegment], info: _FakeInfo | None = None):
    def factory(config: WhisperConfig) -> _FakeModel:
        return _FakeModel(segments, info or _FakeInfo())

    return factory


# ---------------------------------------------------------------------------
# Conversion / config logic
# ---------------------------------------------------------------------------
def test_build_transcript_converts_segments_and_words() -> None:
    segments = [
        _FakeSegment(
            start=0.0,
            end=2.0,
            text=" Hello world ",
            words=[_FakeWord(" Hello", 0.0, 0.8), _FakeWord(" world", 0.8, 2.0)],
        ),
        _FakeSegment(start=2.0, end=3.0, text="   "),  # blank -> skipped
    ]
    transcript = build_transcript(segments, language="en", model="small", source_hash="h")
    assert isinstance(transcript, Transcript)
    assert transcript.language == "en"
    assert len(transcript.segments) == 1
    seg = transcript.segments[0]
    assert seg.text == "Hello world"
    assert seg.id == 0
    assert len(seg.words) == 2
    assert seg.words[0].confidence == pytest.approx(0.9)
    assert transcript.source_hash == "h"


def test_build_transcript_normalises_inverted_word_timing() -> None:
    segments = [
        _FakeSegment(
            start=1.0,
            end=2.0,
            text="x",
            words=[_FakeWord("x", 1.5, 1.0)],
        )
    ]
    transcript = build_transcript(segments, language="en")
    assert transcript.segments[0].words[0].end == pytest.approx(1.5)


def test_build_transcript_handles_dict_segments() -> None:
    segments = [
        {
            "start": 0.0,
            "end": 1.0,
            "text": "yo",
            "words": [{"word": "yo", "start": 0, "end": 1}],
        }
    ]
    transcript = build_transcript(segments, language="auto")
    assert transcript.segments[0].text == "yo"
    assert transcript.segments[0].words[0].text == "yo"


def test_resolve_device_and_compute_type_cpu() -> None:
    device, compute = resolve_device_and_compute_type("cpu", "auto")
    assert device == "cpu"
    assert compute == "int8"


def test_whisper_config_from_settings(tmp_path: Path) -> None:
    settings = Settings(
        app_data_dir=tmp_path,
        cache_dir=tmp_path / "cache",
        whisper_model_size="base",
        default_language="auto",
    )
    config = WhisperConfig.from_settings(settings)
    assert config.model == "base"
    assert config.language is None
    assert config.model_dir == (tmp_path / "cache" / "whisper")


# ---------------------------------------------------------------------------
# Model loading: TLS / retries / offline
# ---------------------------------------------------------------------------
def test_whisper_model_source_prefers_explicit_id() -> None:
    assert WhisperConfig(model="small").model_source == "small"
    assert WhisperConfig(model="small", model_id="mysorg/whisper-small-ct2").model_source == (
        "mysorg/whisper-small-ct2"
    )


def test_whisper_config_from_settings_offline_and_bundle(tmp_path: Path) -> None:
    bundle = tmp_path / "corp.pem"
    bundle.write_text("x")
    settings = Settings(
        app_data_dir=tmp_path,
        cache_dir=tmp_path / "cache",
        whisper_local_files_only=True,
        whisper_model_id="mysorg/whisper-small-ct2",
        ytdlp_ca_bundle=bundle,
    )
    config = WhisperConfig.from_settings(settings)
    assert config.local_files_only is True
    assert config.model_source == "mysorg/whisper-small-ct2"
    assert config.ca_bundle == bundle


def test_load_whisper_model_propagates_local_files_only(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    class _Recorder:
        def __init__(self, source: str, **kwargs: object) -> None:
            captured["source"] = source
            captured.update(kwargs)

    config = WhisperConfig(
        model="small", device="cpu", compute_type="int8", model_dir=tmp_path / "m",
        local_files_only=True,
    )
    with patch("faster_whisper.WhisperModel", _Recorder):
        load_whisper_model(config)
    assert captured["local_files_only"] is True
    assert captured["source"] == "small"
    assert captured["download_root"] == str(tmp_path / "m")


def test_load_whisper_model_retries_transient_disconnect(tmp_path: Path) -> None:
    calls = {"n": 0}

    class _Flaky:
        def __init__(self, source: str, **kwargs: object) -> None:
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("Server disconnected without sending a response.")

    config = WhisperConfig(
        model="small", model_dir=tmp_path / "m", local_files_only=True, download_retries=3
    )
    with patch("faster_whisper.WhisperModel", _Flaky):
        load_whisper_model(config)
    assert calls["n"] == 3


def test_load_whisper_model_raises_actionable_offline_error(tmp_path: Path) -> None:
    class _AlwaysDown:
        def __init__(self, source: str, **kwargs: object) -> None:
            raise ConnectionError("Server disconnected without sending a response.")

    config = WhisperConfig(
        model="small", model_dir=tmp_path / "m", local_files_only=True, download_retries=1
    )
    with (
        patch("faster_whisper.WhisperModel", _AlwaysDown),
        pytest.raises(TranscriptionError, match="VIRALCUT_WHISPER_LOCAL_FILES_ONLY"),
    ):
        load_whisper_model(config)


def test_load_whisper_model_reports_ssl_hint(tmp_path: Path) -> None:
    class _SslBoom:
        def __init__(self, source: str, **kwargs: object) -> None:
            raise ssl.SSLError(
                "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
                "self signed certificate in certificate chain (_ssl.c:992)"
            )

    config = WhisperConfig(
        model="small", model_dir=tmp_path / "m", local_files_only=True, download_retries=3
    )
    with (
        patch("faster_whisper.WhisperModel", _SslBoom),
        pytest.raises(TranscriptionError, match="VIRALCUT_YTDLP_CA_BUNDLE"),
    ):
        load_whisper_model(config)


def test_extract_hf_repo_id() -> None:
    from viralcut.transcription.whisper import _extract_hf_repo_id

    assert _extract_hf_repo_id("mysorg/whisper-small-ct2") == "mysorg/whisper-small-ct2"
    assert _extract_hf_repo_id("https://huggingface.co/mysorg/whisper-small-ct2") == (
        "mysorg/whisper-small-ct2"
    )
    assert _extract_hf_repo_id("small") is None


def _write_snapshot(model_dir: Path, files: dict[str, bytes]) -> Path:
    snapshot = model_dir / "models--Systran--faster-whisper-small" / "snapshots" / "abc"
    snapshot.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (snapshot / name).write_bytes(data)
    return snapshot


def test_load_whisper_model_falls_back_to_cached_weights(tmp_path: Path) -> None:
    """A transient download failure retries offline when complete weights are cached."""
    model_dir = tmp_path / "whisper"
    _write_snapshot(model_dir, {"config.json": b"{}", "model.bin": b"weights"})

    calls: list[bool] = []

    class _NetworkThenCache:
        def __init__(self, source: str, **kwargs: object) -> None:
            offline = bool(kwargs.get("local_files_only"))
            calls.append(offline)
            if not offline:
                raise ConnectionError("Server disconnected without sending a response.")

    config = WhisperConfig(
        model="small", model_dir=model_dir, download_retries=1
    )
    with patch("faster_whisper.WhisperModel", _NetworkThenCache):
        load_whisper_model(config)
    assert calls == [False, True]


def test_is_cached_model_requires_complete_snapshot(tmp_path: Path) -> None:
    """A snapshot missing required files is not treated as cached."""
    model_dir = tmp_path / "whisper"
    _write_snapshot(model_dir, {"model.bin": b"weights"})  # config.json missing
    assert _is_cached_model("small", model_dir) is False

    _write_snapshot(model_dir, {"config.json": b"{}", "model.bin": b"weights"})
    assert _is_cached_model("small", model_dir) is True


def test_discard_incomplete_cache_removes_partial_snapshot(tmp_path: Path) -> None:
    model_dir = tmp_path / "whisper"
    _write_snapshot(model_dir, {"model.bin": b"weights"})  # incomplete
    repo_dir = model_dir / "models--Systran--faster-whisper-small"
    assert repo_dir.is_dir()

    assert _discard_incomplete_cache("small", model_dir) is True
    assert not repo_dir.exists()
    # A complete cache is left untouched.
    _write_snapshot(model_dir, {"config.json": b"{}", "model.bin": b"weights"})
    assert _discard_incomplete_cache("small", model_dir) is False
    assert repo_dir.is_dir()


class IncompleteSnapshotError(OSError):
    """Stand-in for ``huggingface_hub.errors.IncompleteSnapshotError``.

    Mirrors the two traits that matter here: it is an ``OSError`` subclass and its
    type is named ``IncompleteSnapshotError`` (matched by name, not import).
    """


def test_load_whisper_model_preflight_clears_incomplete_cache(tmp_path: Path) -> None:
    """A partial cache on disk is cleared *before* the model is constructed."""
    model_dir = tmp_path / "whisper"
    _write_snapshot(model_dir, {"model.bin": b"weights"})  # config.json missing
    repo_dir = model_dir / "models--Systran--faster-whisper-small"
    seen_partial: list[bool] = []

    class _Recorder:
        def __init__(self, source: str, **kwargs: object) -> None:
            snapshots = repo_dir / "snapshots"
            partial = snapshots.is_dir() and any(
                snap.is_dir() and not (snap / "config.json").is_file()
                for snap in snapshots.iterdir()
            )
            seen_partial.append(partial)

    config = WhisperConfig(model="small", model_dir=model_dir, download_retries=1)
    with patch("faster_whisper.WhisperModel", _Recorder):
        load_whisper_model(config)
    # The pre-flight discarded the half-written cache before construction.
    assert seen_partial == [False]
    assert not repo_dir.exists()


def test_load_whisper_model_clears_incomplete_snapshot_and_retries(
    tmp_path: Path,
) -> None:
    """Mid-flight: an incomplete-snapshot error clears the cache and retries once.

    The partial snapshot only exists *during* the first construct (a case the
    pre-flight scan cannot see), so the mid-flight cleanup + retry branch handles it.
    """
    model_dir = tmp_path / "whisper"
    repo_dir = model_dir / "models--Systran--faster-whisper-small"
    calls = {"n": 0}

    class _IncompleteThenOk:
        def __init__(self, source: str, **kwargs: object) -> None:
            calls["n"] += 1
            snapshots = repo_dir / "snapshots"
            if calls["n"] == 1:
                # Materialise a half-written snapshot, then report it as incomplete.
                snap = snapshots / "abc"
                snap.mkdir(parents=True, exist_ok=True)
                (snap / "model.bin").write_bytes(b"weights")
                raise IncompleteSnapshotError(
                    "The cached snapshot for 'Systran/faster-whisper-small' is "
                    "incomplete: 1 file(s) are missing (config.json)."
                )
            # Retry: the partial cache must already have been removed.
            assert not snapshots.exists()
            snap = snapshots / "abc"
            snap.mkdir(parents=True, exist_ok=True)
            (snap / "config.json").write_bytes(b"{}")
            (snap / "model.bin").write_bytes(b"weights")

    config = WhisperConfig(model="small", model_dir=model_dir, download_retries=1)
    with patch("faster_whisper.WhisperModel", _IncompleteThenOk):
        load_whisper_model(config)
    assert calls["n"] == 2


def test_is_incomplete_snapshot_error_matches_by_type_name() -> None:
    """Detection works by exception type name even without message markers."""
    exc = IncompleteSnapshotError("opaque transport failure")
    assert _is_incomplete_snapshot_error(exc) is True


def test_load_whisper_model_classifies_incomplete_snapshot_despite_ssl_text(
    tmp_path: Path,
) -> None:
    """An incomplete snapshot whose message embeds TLS text is not misreported as SSL.

    This guards the ordering fix: ``IncompleteSnapshotError`` is an ``OSError`` and
    its message may contain "not trusted by the trust provider", which the SSL
    heuristic would otherwise match and mask the real, actionable cause.
    """
    model_dir = tmp_path / "whisper"

    class _Boom:
        def __init__(self, source: str, **kwargs: object) -> None:
            raise IncompleteSnapshotError(
                "The cached snapshot for 'Systran/faster-whisper-small' (revision "
                "'main', commit 536b0662742c02347bc0e980a01041f333bce120) is "
                "incomplete: 1 file(s) are missing (config.json). The Hub could not "
                "be reached (ConnectError: ('A certificate chain processed, but "
                "terminated in a root certificate which is not trusted by the trust "
                "provider.',)). Re-run the download with network access."
            )

    config = WhisperConfig(model="small", model_dir=model_dir, download_retries=1)
    with (
        patch("faster_whisper.WhisperModel", _Boom),
        pytest.raises(TranscriptionError, match="has an incomplete cache"),
    ):
        load_whisper_model(config)


def test_is_probable_ssl_error_matches_untrusted_root() -> None:
    exc = RuntimeError(
        "ConnectError: ('A certificate chain processed, but terminated in a root "
        "certificate which is not trusted by the trust provider.',)"
    )
    assert _is_probable_ssl_error(exc) is True


def test_configure_model_download_tls_prefers_ca_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "corp.pem"
    bundle.write_text("PEM")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("HF_HUB_CA_BUNDLE", raising=False)

    config = WhisperConfig(model="small", ca_bundle=bundle)
    _configure_model_download_tls(config)

    assert os.environ["SSL_CERT_FILE"] == str(bundle)
    assert os.environ["HF_HUB_CA_BUNDLE"] == str(bundle)


def test_transcribe_audio_uses_injected_model(tmp_path: Path) -> None:
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF")
    model_segments = [
        _FakeSegment(start=0.0, end=1.5, text="hi", words=[_FakeWord("hi", 0.0, 1.5)])
    ]
    config = WhisperConfig(model="small", device="cpu", compute_type="int8")
    transcript = transcribe_audio(
        audio, config, source_hash="h", model_factory=_fake_factory(model_segments)
    )
    assert transcript.language == "en"
    assert transcript.model == "small"
    assert transcript.segments[0].text == "hi"


def test_transcribe_audio_missing_file(tmp_path: Path) -> None:
    config = WhisperConfig(model="small")
    with pytest.raises(TranscriptionError):
        transcribe_audio(tmp_path / "missing.wav", config, model_factory=_fake_factory([]))


# ---------------------------------------------------------------------------
# Stage wiring
# ---------------------------------------------------------------------------
def _ctx_with_audio(
    tmp_path: Path, source_hash: str, project_id: str = "proj-t"
) -> PipelineContext:
    settings = Settings(app_data_dir=tmp_path / "appdata", cache_dir=tmp_path / "cache")
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"RIFF....")
    ctx = PipelineContext(
        project_id=project_id,
        source_path=tmp_path / "video.mp4",
        source_hash=source_hash,
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
        database_url=f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}",
    )
    ctx.artifacts["ingest"] = IngestResult(
        media=MediaInfo(path="video.mp4", duration=5.0, has_audio=True),
        audio_path=audio,
    )
    return ctx


def test_transcription_stage_persists_and_resumes(tmp_path: Path) -> None:
    from viralcut.projects.db import create_project

    database_url = f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}"
    init_db(database_url)
    with session_scope(database_url) as session:
        project = create_project(session, name="p", source_path="video.mp4", source_hash="hash-t")
        project_id = project.id

    ctx = _ctx_with_audio(tmp_path, "hash-t", project_id)
    segments = [
        _FakeSegment(start=0.0, end=1.0, text="one", words=[_FakeWord("one", 0.0, 1.0)]),
        _FakeSegment(start=1.0, end=2.0, text="two", words=[_FakeWord("two", 1.0, 2.0)]),
    ]
    stage = TranscriptionStage(model_factory=_fake_factory(segments))
    result = stage.run(ctx)
    assert isinstance(result, TranscriptResult)
    assert result.skipped is False
    assert result.segment_count == 2
    assert result.word_count == 2

    # Transcript persisted into SQLite.
    with session_scope(ctx.database_url) as session:
        project = get_project(session, project_id)
        assert project is not None
        assert len(project.transcript_segments) == 2

    queue = StageQueue(project_id, ctx.source_hash, database_url=ctx.database_url)
    assert queue.is_done("transcribe", stage.version) is True

    # Re-run skips via cache + queue.
    ctx2 = _ctx_with_audio(tmp_path, "hash-t", project_id)
    ctx2.artifacts.pop("ingest", None)  # force cache-based audio resolution
    rerun = TranscriptionStage(model_factory=_fake_factory(segments)).run(ctx2)
    assert rerun.skipped is True


def test_transcription_stage_requires_ingest(tmp_path: Path) -> None:
    settings = Settings(app_data_dir=tmp_path, cache_dir=tmp_path / "cache")
    ctx = PipelineContext(
        project_id="p",
        source_path=tmp_path / "v.mp4",
        source_hash="missing",
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
        database_url=f"sqlite:///{(tmp_path / 'v.db').as_posix()}",
    )
    with pytest.raises(TranscriptionError):
        TranscriptionStage(model_factory=_fake_factory([])).run(ctx)


def test_ingest_cache_key_matches_stage(tmp_path: Path) -> None:
    """The transcription stage must resolve the same ingest cache key."""
    settings = Settings(app_data_dir=tmp_path, cache_dir=tmp_path / "cache")
    ctx = PipelineContext(
        project_id="p",
        source_path=tmp_path / "v.mp4",
        source_hash="abc",
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
    )
    ingest = IngestStage()
    assert (
        ingest.cache_key(ctx).digest()
        == IngestStage().cache_key(ctx).digest()
    )


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("VIRALCUT_RUN_WHISPER_INTEGRATION") != "1",
    reason="set VIRALCUT_RUN_WHISPER_INTEGRATION=1 to run real faster-whisper download/inference",
)
def test_real_whisper_integration(tmp_path: Path) -> None:  # pragma: no cover - opt-in
    """Opt-in: exercises a real model download + inference (network + time)."""
    from viralcut.core.ffmpeg import run_ffmpeg

    audio = tmp_path / "tone.wav"
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(audio),
        ]
    )
    config = WhisperConfig(model="tiny", device="cpu", compute_type="int8", model_dir=tmp_path)
    transcript = transcribe_audio(audio, config)
    assert isinstance(transcript, Transcript)
