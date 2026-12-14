"""Comprehensive tests for Cloud AI Providers (Nemotron VL, Fish S3 Pro Free, HeyGen Free),
local fallbacks, TTS normalization/chunking, strict privacy/consent gates, and loopback security.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import wave
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.cache import StageCache
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.core.logging import configure_logging, redact_secrets
from viralcut.core.schemas import CandidateClip, Transcript, TranscriptSegment
from viralcut.intelligence.llm import LLMRouter
from viralcut.intelligence.providers.openrouter_vision import OpenRouterNemotronVisionClient
from viralcut.intelligence.scoring import CandidateScorer
from viralcut.intelligence.visual_analysis import (
    ProjectVisualConsent,
    SampledVisualFrame,
    VisualAnalysisArtifact,
    evaluate_visual_privacy_gate,
    extract_safe_visual_frames,
)
from viralcut.intelligence.visual_stage import VisualAnalysisStage
from viralcut.narration.providers.base import ProviderAudioResult, split_text_on_boundaries
from viralcut.narration.providers.fish_audio import FishAudioTTSProvider
from viralcut.narration.providers.heygen_openrouter import HeyGenOpenRouterTTSProvider
from viralcut.narration.tts import (
    resolve_tts_providers,
    synthesize_diagnostic_tone_wav,
    synthesize_speech_with_timings,
)
from viralcut.projects import db as db_ops
from viralcut.providers.errors import (
    ProviderCancelledError,
    ProviderMalformedResponseError,
    ProviderUnavailableError,
)
from viralcut.providers.health import get_safe_provider_status, reset_provider_runtime_states
from viralcut.workers.stage import PipelineContext


def _make_wav_bytes(*, duration_sec: float = 0.35, sample_rate: int = 22050) -> bytes:
    frames = max(1600, int(round(duration_sec * sample_rate)))
    t = np.linspace(0, duration_sec, frames, endpoint=False)
    samples = (np.sin(2.0 * np.pi * 220.0 * t) * 12000.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _make_pcm_bytes(*, duration_sec: float = 0.35, sample_rate: int = 44100) -> bytes:
    frames = max(2000, int(round(duration_sec * sample_rate)))
    t = np.linspace(0, duration_sec, frames, endpoint=False)
    samples = (np.sin(2.0 * np.pi * 260.0 * t) * 12000.0).astype(np.int16)
    return samples.tobytes()


# ---------------------------------------------------------------------------
# 10.1 Configuration, Free Model Guard & Secret Redaction
# ---------------------------------------------------------------------------
def test_settings_defaults_free_models_and_paid_guard() -> None:
    s = Settings()
    assert s.local_only is True
    assert s.openrouter_model == "nvidia/nemotron-3.5-super-vl:free"
    assert s.visual_model == "nvidia/nemotron-3.5-super-vl:free"
    assert s.cloud_visual_enabled is False
    assert s.tts_fish_model == "s3-pro-free"
    assert s.tts_heygen_model == "heygen/heygen-voice-1-turbo:free"

    # Paid models blocked unless explicitly opted in
    with pytest.raises(ValueError, match="s3-pro-free"):
        Settings(tts_fish_model="s3-pro")
    with pytest.raises(ValueError, match="heygen/heygen-voice-1-turbo:free"):
        Settings(tts_heygen_model="heygen/heygen-voice-1-turbo")
    with pytest.raises(ValueError, match=":free"):
        Settings(visual_model="nvidia/nemotron-3.5-super-vl")

    paid_ok = Settings(tts_fish_model="s3-pro", allow_paid_models=True)
    assert paid_ok.tts_fish_model == "s3-pro"

    # Unknown provider rejected cleanly
    with pytest.raises(ValueError):
        Settings(visual_provider="unknown_vendor")  # type: ignore[arg-type]


def test_local_only_disables_all_remote_providers_and_status_hides_secrets() -> None:
    s_local = Settings(
        local_only=True,
        openrouter_api_key="sk-or-v1-secret-openrouter-value-123456",
        fish_api_key="secret-fish-value-123456",
        groq_api_key="gsk_secret_groq_value_123456",
        cloud_visual_enabled=True,
    )
    snap = get_safe_provider_status(s_local)
    dumped = json.dumps(snap)
    assert "sk-or-v1-secret" not in dumped
    assert "secret-fish-value" not in dumped
    assert "gsk_secret_groq" not in dumped
    assert snap["active_tier"] == "local"
    assert snap["cloud_visual_enabled"] is False
    assert snap["providers"]["openrouter_nemotron"]["state"] == "disabled"
    assert snap["providers"]["fish_audio"]["state"] == "disabled"
    assert snap["providers"]["heygen_openrouter"]["state"] == "disabled"

    # Resolve chain in local_only returns ONLY local engines
    chain = resolve_tts_providers(s_local)
    assert all(not p.is_remote for p in chain)

    # Secret redaction scrubs logs cleanly
    scrubbed = redact_secrets(
        "Authorization: Bearer sk-or-v1-abcdef1234567890 gsk_1234567890abcdef VIRALCUT_FISH_API_KEY=fish999"
    )
    assert "sk-or-v1-abcdef" not in scrubbed
    assert "gsk_1234567890" not in scrubbed
    assert "fish999" not in scrubbed


def test_logging_filter_redacts_secrets(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    s = Settings(log_dir=tmp_path)
    logger = configure_logging(s, force=True, log_dir=tmp_path)
    logger.warning("Header Bearer sk-or-v1-neverprintthis1234 and gsk_neverprint987654 failed")
    log_text = (tmp_path / "viralcut.log").read_text(encoding="utf-8")
    assert "neverprintthis1234" not in log_text
    assert "neverprint987654" not in log_text


# ---------------------------------------------------------------------------
# 10.5 Security: Loopback & Proxy Guard
# ---------------------------------------------------------------------------
def test_api_loopback_blocks_non_loopback_host_origin_and_lan_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VIRALCUT_DB_URL", f"sqlite:///{(tmp_path / 'sec.db').as_posix()}")
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    monkeypatch.setenv("VIRALCUT_OPENROUTER_API_KEY", "sk-or-v1-do-not-expose-me-999999")
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "false")
    reset_settings_cache()
    db_ops.reset_engine()

    app = create_app()
    with TestClient(app) as client:
        ok_res = client.get("/api/v1/providers/status")
        assert ok_res.status_code == 200
        assert "do-not-expose" not in ok_res.text

        bad_host = client.get("/api/v1/providers/status", headers={"Host": "192.168.1.50:8000"})
        assert bad_host.status_code == 403

        bad_fwd_for = client.get("/api/v1/providers/status", headers={"X-Forwarded-For": "192.168.1.77"})
        assert bad_fwd_for.status_code == 403

        bad_fwd_host = client.get("/api/v1/providers/status", headers={"X-Forwarded-Host": "my-lan-host:3000"})
        assert bad_fwd_host.status_code == 403

        bad_origin = client.get("/api/v1/providers/status", headers={"Origin": "https://evil.example.com"})
        assert bad_origin.status_code == 403


# ---------------------------------------------------------------------------
# 10.2 OpenRouter / Nemotron Text & Multimodal Visual + Privacy Gate
# ---------------------------------------------------------------------------
def test_openrouter_text_llm_uses_default_free_model(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeResp:
        status_code = 200
        headers = {}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [
                    {"message": {"content": json.dumps({"scores": [{"index": 0, "score": 0.88, "label": "Hook"}]})}}
                ]
            }

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> FakeResp:
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return FakeResp()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    settings = Settings(
        local_only=False,
        llm_provider="openrouter",
        openrouter_api_key="sk-or-v1-mocktestkey12345678",
    )
    router = LLMRouter.from_settings(settings)
    res = router.judge([CandidateClip(id="c1", start=0.0, end=20.0, text="Wait until you hear this story!")])
    assert res is not None and res.scores[0].score == pytest.approx(0.88)
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["payload"]["model"] == "nvidia/nemotron-3.5-super-vl:free"


def test_visual_privacy_gate_blocks_without_consent_or_when_faces_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cv2

    # Create a tiny synthetic video on disk
    vid = tmp_path / "sample.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 4.0, (320, 240))
    for i in range(6):
        frame = np.full((240, 320, 3), (30 + i * 20, 60, 90), dtype=np.uint8)
        writer.write(frame)
    writer.release()

    outbound_calls = {"n": 0}

    class ForbiddenClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> ForbiddenClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, *args: Any, **kwargs: Any) -> Any:
            outbound_calls["n"] += 1
            raise AssertionError("Must NOT perform any network request when privacy gate blocks!")

    monkeypatch.setattr(httpx, "Client", ForbiddenClient)

    s_enabled = Settings(
        local_only=False,
        cloud_visual_enabled=True,
        cloud_visual_require_project_consent=True,
        openrouter_api_key="sk-or-v1-test1234567890",
        app_data_dir=tmp_path,
        cache_dir=tmp_path / "cache",
    )

    # 1. Missing consent -> zero outbound calls
    allowed, _reason = evaluate_visual_privacy_gate(s_enabled, consent=None, source_hash="abc")
    assert allowed is False

    # 2. Stale consent (source_hash changed) -> blocked
    stale = ProjectVisualConsent(approved=True, acknowledged_disclosure=True, approved_for_source_hash="old_hash")
    allowed2, _ = evaluate_visual_privacy_gate(s_enabled, consent=stale, source_hash="new_hash")
    assert allowed2 is False

    # 3. Valid consent, but ALL sampled frames have faces -> stage skips with zero outbound calls
    def always_face(*args: Any, **kwargs: Any) -> list[Any]:
        return [{"x": 10, "y": 10}]

    ctx = PipelineContext(
        project_id="p_face",
        source_path=vid,
        source_hash="h_face",
        cache=StageCache(tmp_path / "cache"),
        settings=s_enabled,
        database_url=f"sqlite:///{(tmp_path / 'vis.db').as_posix()}",
        artifacts={
            "visual_consent": ProjectVisualConsent(
                approved=True,
                acknowledged_disclosure=True,
                approved_for_source_hash="h_face",
            )
        },
    )
    art = VisualAnalysisStage(face_detector_fn=always_face).run(ctx)
    assert art.status == "skipped"
    assert art.frames_sent == 0
    assert art.frames_skipped_privacy > 0
    assert outbound_calls["n"] == 0


def test_nemotron_vision_client_validates_indices_and_rejects_bad_output(monkeypatch: pytest.MonkeyPatch) -> None:
    good_frame = SampledVisualFrame(
        frame_index=0,
        t_sec=4.5,
        image_hash="abc123",
        width=320,
        height=240,
        jpeg_b64=base64.b64encode(b"\xff\xd8\xff").decode("ascii"),
    )
    settings = Settings(
        local_only=False,
        cloud_visual_enabled=True,
        openrouter_api_key="sk-or-v1-test1234567890",
    )
    client = OpenRouterNemotronVisionClient()

    # Case A: Model invents unknown frame_index=9 -> MUST fail
    class UnknownIdxClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> UnknownIdxClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, *args: Any, **kwargs: Any) -> Any:
            class R:
                status_code = 200
                headers = {}

                def json(self) -> dict[str, Any]:
                    return {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "frames": [
                                                {
                                                    "frame_index": 9,
                                                    "observations": [{"description": "desk"}],
                                                }
                                            ],
                                            "summary": "x",
                                        }
                                    )
                                }
                            }
                        ]
                    }

            return R()

    monkeypatch.setattr(httpx, "Client", UnknownIdxClient)
    with pytest.raises(ProviderMalformedResponseError, match="unknown frame_index"):
        client.analyze_frames([good_frame], settings=settings, source_hash="sh1")

    # Case B: Valid frame_index=0 maps back to exact local timestamp 4.5s
    class ValidClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> ValidClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, *args: Any, **kwargs: Any) -> Any:
            class R:
                status_code = 200
                headers = {"x-request-id": "req-42"}

                def json(self) -> dict[str, Any]:
                    return {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "frames": [
                                                {
                                                    "frame_index": 0,
                                                    "observations": [
                                                        {
                                                            "description": "A laptop sits on a wooden studio desk.",
                                                            "category": "object",
                                                            "confidence": 0.85,
                                                        }
                                                    ],
                                                    "composition": "medium shot",
                                                    "salient_objects": ["laptop", "desk"],
                                                    "visual_continuity_notes": [],
                                                }
                                            ],
                                            "summary": "Studio desk scene.",
                                            "limitations": [],
                                        }
                                    )
                                }
                            }
                        ]
                    }

            return R()

    monkeypatch.setattr(httpx, "Client", ValidClient)
    res = client.analyze_frames([good_frame], settings=settings, source_hash="sh1")
    assert res.status == "completed"
    assert res.frames[0].t_sec == 4.5
    assert res.frames[0].salient_objects == ["laptop", "desk"]
    assert res.request_id == "req-42"
    assert res.batches_completed == 1
    assert res.batches_total == 1


def test_nemotron_vision_batches_one_by_one_and_preserves_partial_success(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = [
        SampledVisualFrame(
            frame_index=i,
            t_sec=float(i * 3.0),
            image_hash=f"h{i}",
            width=320,
            height=240,
            jpeg_b64=base64.b64encode(b"\xff\xd8\xff").decode("ascii"),
        )
        for i in range(5)
    ]
    settings = Settings(
        local_only=False,
        cloud_visual_enabled=True,
        openrouter_api_key="sk-or-v1-test1234567890",
        visual_batch_size=2,
    )
    client = OpenRouterNemotronVisionClient()
    batch_payload_sizes: list[int] = []
    progress_events: list[tuple[int, int, int]] = []

    class BatchedMockClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> BatchedMockClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> Any:
            import re as _re

            parts = json["messages"][1]["content"]
            idxs = [
                int(m.group(1))
                for p in parts
                if p.get("type") == "text"
                for m in [_re.match(r"Frame index (\d+):", p.get("text", ""))]
                if m
            ]
            batch_payload_sizes.append(len(idxs))

            class R:
                def __init__(self, code: int, body: dict[str, Any]) -> None:
                    self.status_code = code
                    self._body = body
                    self.text = "rate limit"
                    self.headers = {"x-request-id": f"b-{len(batch_payload_sizes)}"}

                def json(self) -> dict[str, Any]:
                    return self._body

            # Fail 3rd batch with 429 -> should keep first 2 batches (4 frames) intact!
            if len(batch_payload_sizes) == 3:
                return R(429, {"error": "rate limit"})

            return R(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"frames": ['
                                    + ",".join(
                                        f'{{"frame_index": {fi}, "observations": [{{"description": "Scene {fi}", "category": "action_or_scene", "confidence": 0.7}}], "composition": "wide", "salient_objects": ["obj{fi}"], "visual_continuity_notes": []}}'
                                        for fi in idxs
                                    )
                                    + f'], "summary": "Batch {len(batch_payload_sizes)} ok.", "limitations": []}}'
                                )
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr(httpx, "Client", BatchedMockClient)
    res = client.analyze_frames(
        frames,
        settings=settings,
        source_hash="sh-batch",
        progress_callback=lambda done, tot, fdone: progress_events.append((done, tot, fdone)),
    )
    assert batch_payload_sizes == [2, 2, 1]
    assert res.batches_total == 3
    assert res.batches_completed == 2
    assert res.frames_sent == 4
    assert [f.frame_index for f in res.frames] == [0, 1, 2, 3]
    assert progress_events == [(1, 3, 2), (2, 3, 4)]
    assert any("stopped early" in lim.lower() for lim in res.limitations)


# ---------------------------------------------------------------------------
# 10.3 TTS Tests (Fish S3 Pro Free -> HeyGen OpenRouter Free -> Local)
# ---------------------------------------------------------------------------
def test_tts_boundary_chunking_and_fish_heygen_fallback_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_provider_runtime_states()

    long_script = " ".join(["This sentence proves how chunking handles long narration cleanly."] * 85)
    assert len(long_script) > 4800
    parts = split_text_on_boundaries(long_script, max_chars=4500)
    assert len(parts) >= 2
    assert all(len(p) <= 4500 for p in parts)

    requests_seen: list[dict[str, Any]] = []
    wav_bytes = _make_wav_bytes(duration_sec=0.45, sample_rate=22050)
    pcm_bytes = _make_pcm_bytes(duration_sec=0.45, sample_rate=44100)

    class ChainMockClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> ChainMockClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> Any:
            requests_seen.append({"url": url, "json": json, "headers": headers})

            class R:
                def __init__(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                    self.status_code = code
                    self.content = body
                    self.text = body.decode("utf-8", errors="ignore")
                    self.headers = {"content-type": ctype, "x-request-id": "tts-req-1"}

                def json(self) -> Any:
                    import json as _j

                    return _j.loads(self.content.decode("utf-8"))

            # First hit Fish direct -> return 429 rate-limit -> should fall back to HeyGen!
            if "api.fish.audio" in url:
                assert headers["model"] == "s3-pro-free"
                return R(429, b'{"error": "rate limited"}')

            # Second hit HeyGen via OpenRouter -> return JSON with base64 PCM + exact word timings
            assert url == "https://openrouter.ai/api/v1/audio/speech"
            assert json["model"] == "heygen/heygen-voice-1-turbo:free"
            assert json["provider"] == {"only": ["heygen"]}
            payload = {
                "audio_base64": base64.b64encode(pcm_bytes).decode("ascii"),
                "sample_rate": 44100,
                "channels": 1,
                "words": [
                    {"word": "Hello", "start": 0.0, "end": 0.18},
                    {"word": "world", "start": 0.20, "end": 0.42},
                ],
            }
            return R(200, _j_dumps_bytes(payload), ctype="application/json")

    def _j_dumps_bytes(obj: dict[str, Any]) -> bytes:
        return json.dumps(obj).encode("utf-8")

    monkeypatch.setattr(httpx, "Client", ChainMockClient)

    s = Settings(
        local_only=False,
        fish_api_key="fish-test-key",
        openrouter_api_key="sk-or-v1-testkey123456",
        cache_dir=tmp_path / "cache",
    )
    out_wav = tmp_path / "narration.wav"
    syn = synthesize_speech_with_timings(
        "Hello world",
        out_wav,
        voice_id="female_story",
        speed=1.0,
        cache_dir=tmp_path / "cache",
        settings=s,
    )
    assert syn.provider_id == "heygen_openrouter"
    assert syn.model_id == "heygen/heygen-voice-1-turbo:free"
    assert syn.timing_kind == "provider_exact"
    assert syn.wav_path.is_file()
    assert syn.is_diagnostic_tone is False
    with wave.open(str(syn.wav_path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000

    # Verify cancellation aborts immediately without calling fallback
    with pytest.raises(ProviderCancelledError):
        synthesize_speech_with_timings(
            "Cancel this",
            tmp_path / "cancelled.wav",
            settings=s,
            cancel_check=lambda: True,
        )


def test_tts_never_passes_diagnostic_tone_as_narration_success(tmp_path: Path) -> None:
    class BrokenProvider:
        provider_id = "broken"
        is_remote = False
        max_chars_per_request = 1000

        def model_id(self, s: Settings) -> str:
            return "broken"

        def is_configured(self, s: Settings) -> bool:
            return True

        def synthesize_chunk(self, *args: Any, **kwargs: Any) -> ProviderAudioResult:
            raise ProviderUnavailableError("broken locally", provider_id="broken")

    s = Settings(local_only=True, cache_dir=tmp_path / "cache")
    with pytest.raises(ProviderUnavailableError):
        synthesize_speech_with_timings(
            "Test speech",
            tmp_path / "fail.wav",
            settings=s,
            providers=[BrokenProvider()],
        )

    # Explicit diagnostic tone helper marks itself non-speech cleanly
    diag = synthesize_diagnostic_tone_wav("Diagnostic", tmp_path / "diag.wav", voice_id="male_deep", speed=1.0)
    assert diag.is_diagnostic_tone is True
    assert diag.engine_voice == "diagnostic-tone-not-speech"


# ---------------------------------------------------------------------------
# 10.4 Pipeline Integration & Candidate Ranking Visual Neutrality
# ---------------------------------------------------------------------------
def test_candidate_scoring_keeps_missing_visual_neutral_and_uses_valid_evidence() -> None:
    cand = CandidateClip(
        id="c1",
        start=2.0,
        end=22.0,
        text="Look at this wooden laptop studio setup breaking all records!",
    )
    base = CandidateScorer().score([cand]).candidates[0]
    skipped_art = VisualAnalysisArtifact(status="skipped", skip_reason="Consent off")
    with_skipped = CandidateScorer().score([cand], visual_analysis=skipped_art, visual_weight=0.15).candidates[0]
    assert with_skipped.scores["final"] == pytest.approx(base.scores["final"])

    # Now supply completed visual observations matching candidate words
    from viralcut.intelligence.visual_analysis import AnalyzedFrameResult, VisualObservationItem

    completed_art = VisualAnalysisArtifact(
        status="completed",
        frames_sent=1,
        frames=[
            AnalyzedFrameResult(
                frame_index=0,
                t_sec=10.0,
                observations=[VisualObservationItem(description="Laptop on wooden studio desk.", category="object")],
                salient_objects=["laptop", "studio", "wooden"],
            )
        ],
    )
    boosted = CandidateScorer().score([cand], visual_analysis=completed_art, visual_weight=0.15).candidates[0]
    assert boosted.scores["visual_relevance"] > 0.65
    assert "visual:" in (boosted.rationale or "")
    # Timestamps untouched
    assert boosted.start == 2.0 and boosted.end == 22.0


def test_project_visual_consent_api_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VIRALCUT_DB_URL", f"sqlite:///{(tmp_path / 'vc.db').as_posix()}")
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "false")
    monkeypatch.setenv("VIRALCUT_CLOUD_VISUAL_ENABLED", "true")
    monkeypatch.setenv("VIRALCUT_OPENROUTER_API_KEY", "sk-or-v1-secret-test-key-0000")
    reset_settings_cache()
    db_ops.reset_engine()

    app = create_app()
    with TestClient(app) as client:
        with db_ops.session_scope() as session:
            proj = db_ops.create_project(
                session,
                name="Consent Test",
                source_path=str(tmp_path / "dummy.mp4"),
                source_hash="hash_v1",
            )
            pid = proj.id

        r0 = client.get(f"/api/v1/projects/{pid}/visual-consent")
        assert r0.status_code == 200
        assert r0.json()["consent"]["approved"] is False

        # Approving without acknowledging disclosure -> 400
        bad = client.put(
            f"/api/v1/projects/{pid}/visual-consent",
            json={"approved": True, "acknowledged_disclosure": False},
        )
        assert bad.status_code == 400

        ok = client.put(
            f"/api/v1/projects/{pid}/visual-consent",
            json={"approved": True, "acknowledged_disclosure": True},
        )
        assert ok.status_code == 200
        data = ok.json()
        assert data["consent"]["approved"] is True
        assert data["consent"]["valid_for_current_source"] is True
        assert "sk-or-v1" not in ok.text

        rev = client.put(
            f"/api/v1/projects/{pid}/visual-consent",
            json={"approved": False, "acknowledged_disclosure": False},
        )
        assert rev.status_code == 200
        assert rev.json()["consent"]["approved"] is False


def test_tts_explicit_provider_override_and_studio2_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_provider_runtime_states()

    pcm_bytes = _make_pcm_bytes(duration_sec=0.4, sample_rate=44100)
    urls_called: list[str] = []

    class HeyGenFirstClient:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> HeyGenFirstClient:
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> Any:
            urls_called.append(url)

            class R:
                status_code = 200
                headers = {"content-type": "application/json", "x-request-id": "hg-pref-1"}

                def json(self) -> Any:
                    return {
                        "audio_base64": base64.b64encode(pcm_bytes).decode("ascii"),
                        "sample_rate": 44100,
                        "channels": 1,
                        "words": [
                            {"word": "HeyGen", "start": 0.0, "end": 0.18},
                            {"word": "works", "start": 0.2, "end": 0.38},
                        ],
                    }

                @property
                def content(self) -> bytes:
                    return b"{}"

                @property
                def text(self) -> str:
                    return "{}"

            return R()

    monkeypatch.setattr(httpx, "Client", HeyGenFirstClient)

    settings = Settings(
        local_only=False,
        fish_api_key="fish-test-secret-0001",
        openrouter_api_key="sk-or-v1-test1234567890",
        app_data_dir=tmp_path,
        cache_dir=tmp_path / "cache",
    )

    assert resolve_tts_providers(settings, preferred_provider="heygen_openrouter")[0].provider_id == "heygen_openrouter"
    assert resolve_tts_providers(settings, preferred_provider="fish_audio")[0].provider_id == "fish_audio"

    syn = synthesize_speech_with_timings(
        "HeyGen works.",
        tmp_path / "heygen_pref.wav",
        voice_id="male_deep",
        speed=1.0,
        settings=settings,
        preferred_provider="heygen_openrouter",
    )
    assert syn.provider_id == "heygen_openrouter"
    assert urls_called == ["https://openrouter.ai/api/v1/audio/speech"]

    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "false")
    monkeypatch.setenv("VIRALCUT_OPENROUTER_API_KEY", "sk-or-v1-test1234567890")
    monkeypatch.setenv("VIRALCUT_FISH_API_KEY", "fish-test-secret-0001")
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_DB_URL", f"sqlite:///{(tmp_path / 'vc.db').as_posix()}")
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    reset_settings_cache()
    db_ops.reset_engine()
    try:
        with TestClient(create_app()) as client:
            eng_res = client.get("/api/v1/studio2/engines")
            assert eng_res.status_code == 200
            assert "sk-or-v1" not in eng_res.text
            assert "fish-test-secret" not in eng_res.text
            engines = {e["id"]: e for e in eng_res.json()}
            assert {"auto", "fish_audio", "heygen_openrouter", "kokoro_local", "windows_local"} <= set(engines)
            assert engines["heygen_openrouter"]["configured"] is True
            assert engines["fish_audio"]["configured"] is True

            urls_called.clear()
            prev_res = client.post(
                "/api/v1/studio2/voices/male_deep/preview?tts_provider=heygen_openrouter&speed=1.0"
            )
            assert prev_res.status_code == 200
            assert prev_res.headers.get("content-type", "").startswith("audio/wav")
            assert prev_res.headers.get("x-clippy-tts-provider") == "heygen_openrouter"
            assert "heygen-voice-1-turbo" in prev_res.headers.get("x-clippy-tts-model", "")
            assert urls_called == ["https://openrouter.ai/api/v1/audio/speech"]
    finally:
        reset_settings_cache()
        db_ops.reset_engine()


# ---------------------------------------------------------------------------
# 10.6 Opt-In Live Provider Smoke Test (Skipped unless CLIPPY_LIVE_PROVIDER_TESTS=1)
# ---------------------------------------------------------------------------
@pytest.mark.integration
def test_live_providers_opt_in_smoke(tmp_path: Path) -> None:
    if os.environ.get("CLIPPY_LIVE_PROVIDER_TESTS", "").strip() != "1":
        pytest.skip("Set CLIPPY_LIVE_PROVIDER_TESTS=1 to run opt-in live provider smoke test")

    settings = Settings()
    assert not settings.local_only
    # Non-sensitive synthetic text smoke only
    out_wav = tmp_path / "live_smoke.wav"
    syn = synthesize_speech_with_timings(
        "Audio engine check complete.",
        out_wav,
        voice_id="female_story",
        speed=1.0,
        settings=settings,
    )
    assert syn.wav_path.is_file() and syn.duration > 0.3
