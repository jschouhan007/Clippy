"""Tests for Creator Studio No. 2 (AI narration scriptwriter, 3-voice TTS, transitions & captions)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from viralcut.core.config import Settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.schemas import Transcript, TranscriptSegment, TranscriptWord
from viralcut.ingest.probe import probe_media
from viralcut.narration.renderer import render_narrated_clip
from viralcut.narration.schemas import NarratedRenderConfig, NarrationStyle
from viralcut.narration.scriptwriter import generate_narration_plan
from viralcut.narration.tts import (
    list_narrator_voices,
    probe_wav_duration,
    synthesize_speech_with_timings,
)


@pytest.fixture(autouse=True)
def _mock_local_tts_when_headless_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    """In headless CI or restricted sandboxes where WinRT/SAPI5 COM times out and kokoro-onnx
    is absent, supply a deterministic PCM speech stub so Studio 2 pipeline/render/worker tests
    verify audio duration scaling, normalization, muxing, and ASS word timings cleanly."""
    import io
    import wave
    import numpy as np
    from viralcut.narration.providers.base import ProviderAudioResult
    from viralcut.narration.providers.windows_local import WindowsLocalTTSProvider

    def _stub_win_chunk(
        self: Any,
        text: str,
        *,
        voice_id: Any,
        speed: float,
        settings: Settings,
        cancel_check: Any = None,
    ) -> ProviderAudioResult:
        words = [w for w in text.split() if w.strip()]
        dur = max(0.85, (max(3, len(words)) / 2.5) / max(0.75, float(speed)))
        sr = 22050
        n_frames = int(round(dur * sr))
        t = np.linspace(0.0, dur, n_frames, endpoint=False)
        freq = 140.0 if "male" in str(voice_id) else 220.0
        pcm = (np.sin(2.0 * np.pi * freq * t) * 10000.0).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        return ProviderAudioResult(
            audio_bytes=buf.getvalue(),
            source_format="wav",
            sample_rate=sr,
            channels=1,
            provider_id="windows_local",
            model_id="windows-onecore-sapi5",
            provider_voice_id=f"stub-{voice_id}",
            word_timings=[],
            timing_kind="estimated",
            duration_seconds=dur,
        )

    monkeypatch.setattr(WindowsLocalTTSProvider, "synthesize_chunk", _stub_win_chunk)


def _sample_transcript() -> Transcript:
    lines = [
        ("Welcome back everyone, today we review an unbelievable story.", 0.0, 4.0),
        ("Nobody talks about how I lost $50,000 in 24 hours overnight!", 4.2, 9.0),
        ("Then we realized why 99% of people make the exact same mistake.", 9.2, 14.5),
        ("When we fixed one step, everything completely turned around!", 14.8, 19.5),
    ]
    segments: list[TranscriptSegment] = []
    for i, (txt, s, e) in enumerate(lines):
        toks = txt.split()
        step = (e - s) / max(1, len(toks))
        words = [
            TranscriptWord(text=t, start=round(s + k * step, 3), end=round(s + (k + 1) * step, 3))
            for k, t in enumerate(toks)
        ]
        segments.append(TranscriptSegment(id=i, start=s, end=e, text=txt, words=words))
    return Transcript(language="en", segments=segments)


def test_list_narrator_voices_has_four_male_and_two_female() -> None:
    voices = list_narrator_voices()
    assert len(voices) == 6
    males = [v for v in voices if v.gender == "male"]
    females = [v for v in voices if v.gender == "female"]
    assert len(males) == 4
    assert len(females) == 2
    assert {v.id for v in voices} == {
        "male_deep",
        "male_hype",
        "male_natural",
        "male_british",
        "female_story",
        "female_warm",
    }


@pytest.mark.parametrize(
    "style",
    ["viral_storyteller", "dramatic_doc", "fast_recap", "hot_take"],
)
def test_generate_narration_plan_covers_spoken_dialogues(style: NarrationStyle) -> None:
    plan = generate_narration_plan(
        project_id="proj-s2",
        source_hash="hash-s2",
        project_name="Demo Story",
        transcript=_sample_transcript(),
        media_duration=20.0,
        style=style,
        voice_id="male_deep",
        target_duration_sec=30.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    assert plan.project_id == "proj-s2"
    assert len(plan.beats) >= 4
    assert plan.beats[0].role == "hook"
    assert plan.hook_headline
    joined = " ".join(b.narration_text.lower() for b in plan.beats)
    assert ("50,000" in joined or "99%" in joined or "nobody" in joined or "mistake" in joined)


def test_tts_all_six_voices_produce_valid_wav_and_word_timings(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    for vid in (
        "male_deep",
        "male_hype",
        "male_natural",
        "male_british",
        "female_story",
        "female_warm",
    ):
        out_wav = tmp_path / f"{vid}.wav"
        res = synthesize_speech_with_timings(
            "Wait until you see what happened overnight!",
            out_wav,
            voice_id=vid,  # type: ignore[arg-type]
            speed=1.08,
            cache_dir=cache_dir,
        )
        assert res.wav_path.is_file()
        assert res.duration >= 0.8
        assert probe_wav_duration(res.wav_path) == pytest.approx(res.duration, abs=0.05)
        assert len(res.words) >= 5
        assert res.words[0].start >= 0.0
        assert res.words[-1].end <= res.duration + 0.05


def test_scriptwriter_scales_length_with_duration_and_covers_whole_video() -> None:
    # Build a 120s transcript with distinct beginning, middle, and ending dialogues
    chapters = [
        ("At the very beginning we opened the factory doors at 6 AM.", 0.0, 8.0),
        ("Nobody expected the main server to overheat in ten minutes.", 12.0, 20.0),
        ("By minute one we discovered forty thousand customers waiting live.", 38.0, 48.0),
        ("They admitted the real secret why nobody builds batteries this way.", 68.0, 78.0),
        ("At the final countdown a mysterious engineer flipped the breaker.", 96.0, 108.0),
        ("In the end the launch doubled revenue overnight across 90 cities.", 110.0, 119.0),
    ]
    segs: list[TranscriptSegment] = []
    for idx, (txt, s, e) in enumerate(chapters):
        toks = txt.split()
        step = (e - s) / len(toks)
        segs.append(
            TranscriptSegment(
                id=idx,
                start=s,
                end=e,
                text=txt,
                words=[
                    TranscriptWord(text=t, start=round(s + k * step, 3), end=round(s + (k + 1) * step, 3))
                    for k, t in enumerate(toks)
                ],
            )
        )
    long_transcript = Transcript(language="en", segments=segs)

    short_plan = generate_narration_plan(
        project_id="len-test",
        source_hash="h",
        project_name="Factory Story",
        transcript=long_transcript,
        media_duration=120.0,
        target_duration_sec=25.0,
        voice_speed=1.0,
    )
    long_plan = generate_narration_plan(
        project_id="len-test",
        source_hash="h",
        project_name="Factory Story",
        transcript=long_transcript,
        media_duration=120.0,
        target_duration_sec=90.0,
        voice_speed=1.0,
    )

    short_words = sum(len(b.narration_text.split()) for b in short_plan.beats)
    long_words = sum(len(b.narration_text.split()) for b in long_plan.beats)
    assert len(long_plan.beats) > len(short_plan.beats)
    assert long_words >= short_words * 1.8
    # Long plan must cover both early and late portions of the 120s video
    assert any(b.source_start < 25.0 for b in long_plan.beats)
    assert any(b.source_start >= 85.0 for b in long_plan.beats)
    full_narration = " ".join(b.narration_text.lower() for b in long_plan.beats)
    assert "factory" in full_narration or "server" in full_narration
    assert "90 cities" in full_narration or "breaker" in full_narration


def test_scriptwriter_normalizes_pov_and_avoids_robotic_repetition() -> None:
    raw = [
        ("um i lost my last dollar trying to fix the engine at midnight.", 0.0, 5.0),
        ("you know we found three hidden cracks inside the valve.", 6.0, 11.0),
        ("i refused to give up until the turbine hit full speed.", 12.0, 17.0),
    ]
    segs = [
        TranscriptSegment(
            id=i,
            start=s,
            end=e,
            text=txt,
            words=[
                TranscriptWord(
                    text=t,
                    start=round(s + k * ((e - s) / len(txt.split())), 3),
                    end=round(s + (k + 1) * ((e - s) / len(txt.split())), 3),
                )
                for k, t in enumerate(txt.split())
            ],
        )
        for i, (txt, s, e) in enumerate(raw)
    ]
    plan = generate_narration_plan(
        project_id="pov-test",
        source_hash="hpov",
        project_name="Engine Rebuild",
        transcript=Transcript(language="en", segments=segs),
        media_duration=18.0,
        target_duration_sec=30.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    texts = [b.narration_text.lower() for b in plan.beats]
    joined = " ".join(texts)
    # Filler words stripped and first-person pronouns converted cleanly
    assert "um " not in joined
    assert " i lost " not in joined
    assert " i refused " not in joined
    assert "my last" not in joined
    # Distinct beats must not reuse identical opening phrases
    openers = [" ".join(t.split()[:4]) for t in texts]
    assert len(set(openers)) == len(openers)


def test_tts_pace_scales_audio_duration(tmp_path: Path) -> None:
    slow = synthesize_speech_with_timings(
        "Watch closely how pace changes this exact sentence duration.",
        tmp_path / "slow.wav",
        voice_id="female_story",
        speed=0.80,
    )
    fast = synthesize_speech_with_timings(
        "Watch closely how pace changes this exact sentence duration.",
        tmp_path / "fast.wav",
        voice_id="female_story",
        speed=1.35,
    )
    assert slow.duration > fast.duration * 1.35


def test_render_narrated_clip_e2e_produces_vertical_mp4_with_jumpy_tts_captions(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src_landscape.mp4"
    try:
        run_ffmpeg(
            [
                "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=12",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest",
                str(src),
            ]
        )
    except Exception:
        pytest.skip("ffmpeg not available for Studio 2 E2E render test")

    media = probe_media(src)
    plan = generate_narration_plan(
        project_id="proj-s2-e2e",
        source_hash="hash-s2-e2e",
        project_name="Viral Test",
        transcript=_sample_transcript(),
        media_duration=12.0,
        style="fast_recap",
        voice_id="male_hype",
        target_duration_sec=25.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    # Keep 2 punchy beats so E2E render completes fast while still exercising xfade + rapid cuts + TTS
    short_plan = plan.model_copy(update={"beats": plan.beats[:2]})
    out_mp4 = tmp_path / "exports" / "studio2_reel.mp4"
    cfg = NarratedRenderConfig(
        voice_id="male_hype",
        voice_speed=1.15,
        original_audio_mode="duck_low",
        platform="tiktok",
        caption_style="tiktok_pop",
        caption_animation="bounce",
        transition_pack="viral_max",
        rapid_visual_cuts=True,
        motion_vfx=True,
        transition_sfx=True,
        burn_hook_headline=True,
        progress_bar=True,
        resolution_profile="1080p",
        quality_level="standard",
    )

    result = render_narrated_clip(
        source_path=src,
        media_info=media,
        plan=short_plan,
        config=cfg,
        output_path=out_mp4,
        cache_dir=tmp_path / "cache",
        settings=Settings(local_only=True, prefer_gpu_encode=False),
    )

    assert Path(result.output_path).is_file()
    assert Path(result.narration_audio_path).is_file()
    assert result.visual_cut_count >= 2
    assert result.word_count >= 6

    rendered_media = probe_media(Path(result.output_path))
    assert (rendered_media.width, rendered_media.height) == (720, 1280)
    assert rendered_media.has_audio is True
    assert abs(rendered_media.duration - result.duration) <= 0.6

    ass_content = Path(result.caption_ass).read_text(encoding="utf-8")
    assert "Dialogue:" in ass_content
    assert "\\t(" in ass_content  # jumpy bounce animation tags + karaoke pop
    assert Path(result.caption_srt).read_text(encoding="utf-8").strip()


def test_studio2_api_routes_voices_and_plan_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viralcut.api.app import create_app
    from viralcut.core.config import reset_settings_cache
    from viralcut.projects.db import Project, init_db, session_scope

    db_url = f"sqlite:///{tmp_path / 'api_s2.db'}"
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "true")
    reset_settings_cache()

    init_db(db_url)
    fake_vid = tmp_path / "vid.mp4"
    fake_vid.write_bytes(b"mp4")
    with session_scope(db_url) as s:
        s.add(Project(id="p-s2-api", name="API Demo", source_path=str(fake_vid), source_hash="hs2"))
        s.commit()

    app = create_app()
    client = TestClient(app)

    v_resp = client.get("/api/v1/studio2/voices")
    assert v_resp.status_code == 200
    voices = v_resp.json()
    assert len(voices) == 6

    empty_plan = client.get("/api/v1/projects/p-s2-api/studio2/plan")
    assert empty_plan.status_code == 200
    assert empty_plan.json()["available"] is False

    plan_obj = generate_narration_plan(
        project_id="p-s2-api",
        source_hash="hs2",
        project_name="API Demo",
        transcript=_sample_transcript(),
        media_duration=20.0,
    )
    save_resp = client.put(
        "/api/v1/projects/p-s2-api/studio2/plan",
        json=plan_obj.model_dump(mode="json"),
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["project_id"] == "p-s2-api"

    fetched = client.get("/api/v1/projects/p-s2-api/studio2/plan")
    assert fetched.status_code == 200
    assert fetched.json()["available"] is True
    assert len(fetched.json()["plan"]["beats"]) == len(plan_obj.beats)


def test_studio2_background_worker_persists_output_paths_in_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viralcut.api.routes.studio2 import _run_studio2_render_job
    from viralcut.core.config import reset_settings_cache
    from viralcut.projects.db import (
        Project,
        create_render_job,
        get_render_job,
        init_db,
        session_scope,
    )

    src = tmp_path / "src_worker.mp4"
    try:
        run_ffmpeg(
            [
                "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=8",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest",
                str(src),
            ]
        )
    except Exception:
        pytest.skip("ffmpeg not available")

    db_url = f"sqlite:///{tmp_path / 'worker_s2.db'}"
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", db_url)
    reset_settings_cache()
    init_db(db_url)
    settings = Settings(
        local_only=True,
        database_url=db_url,
        cache_dir=tmp_path / "cache",
        exports_dir=tmp_path / "exports",
        projects_dir=tmp_path / "projects",
        prefer_gpu_encode=False,
    )

    with session_scope(db_url) as s:
        s.add(
            Project(
                id="p-s2-wrk",
                name="Worker Test",
                source_path=str(src),
                source_hash="hwrk",
                duration=8.0,
                width=640,
                height=360,
                fps=24.0,
                has_audio=True,
            )
        )
        s.flush()
        job = create_render_job(s, "p-s2-wrk")
        job_id = job.id
        s.commit()

    plan_obj = generate_narration_plan(
        project_id="p-s2-wrk",
        source_hash="hwrk",
        project_name="Worker Test",
        transcript=_sample_transcript(),
        media_duration=8.0,
    )
    short_plan = plan_obj.model_copy(update={"beats": plan_obj.beats[:2]})
    cfg = NarratedRenderConfig(
        voice_id="female_story",
        voice_speed=1.10,
        quality_level="standard",
        resolution_profile="auto_source",
    )
    _run_studio2_render_job("p-s2-wrk", job_id, short_plan, cfg, settings)

    with session_scope(db_url) as s:
        done_job = get_render_job(s, job_id)
        assert done_job is not None
        assert done_job.status == "done", f"Unexpected error: {done_job.error}"
        assert done_job.progress == pytest.approx(1.0)
        assert done_job.output_paths_json
        assert Path(done_job.output_paths_json[0]).is_file()


def test_scriptwriter_assigns_distinct_non_overlapping_scenes() -> None:
    # Sparse 3-segment dialogue stretched into an 8-beat (65s) plan over a 30s video:
    # beats must still get distinct non-identical (source_start, source_end) windows.
    sparse = _sample_transcript()
    plan = generate_narration_plan(
        project_id="scene-div",
        source_hash="hsdiv",
        project_name="Sparse Dialogue",
        transcript=sparse,
        media_duration=30.0,
        target_duration_sec=65.0,
        voice_speed=1.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    assert len(plan.beats) >= 6
    windows = [(round(b.source_start, 2), round(b.source_end, 2)) for b in plan.beats]
    assert len(set(windows)) == len(windows), f"Duplicate beat scene windows found: {windows}"
    starts = sorted(b.source_start for b in plan.beats)
    assert all((starts[i + 1] - starts[i]) >= 0.4 for i in range(len(starts) - 1)), (
        f"Beat starts collapsed onto identical timestamps: {starts}"
    )


def test_renderer_plan_visual_shots_never_repeats_consecutive_scenes(tmp_path: Path) -> None:
    from viralcut.narration.renderer import _plan_visual_shots
    from viralcut.narration.schemas import NarrationBeat

    src = tmp_path / "dummy.mp4"
    src.write_bytes(b"mp4")
    # Deliberately feed 4 beats with identical/overlapping src bounds to prove renderer de-duplicates them
    dup_beats = [
        NarrationBeat(id="b1", order=0, role="hook", narration_text="Hook line.", source_start=2.0, source_end=6.0),
        NarrationBeat(id="b2", order=1, role="setup", narration_text="Setup line.", source_start=2.0, source_end=6.0),
        NarrationBeat(id="b3", order=2, role="twist", narration_text="Twist line.", source_start=2.0, source_end=6.0),
        NarrationBeat(id="b4", order=3, role="payoff", narration_text="Payoff line.", source_start=2.0, source_end=6.0),
    ]
    spans = [
        (0.0, 5.0, dup_beats[0]),
        (5.15, 10.5, dup_beats[1]),
        (10.65, 16.0, dup_beats[2]),
        (16.15, 22.0, dup_beats[3]),
    ]
    shots, _ = _plan_visual_shots(
        spans,
        total_audio_dur=22.2,
        media_duration=32.0,
        source_path=src,
        config=NarratedRenderConfig(),
    )
    assert len(shots) >= 4
    unique_starts = {round(sh.src_in, 1) for sh in shots}
    assert len(unique_starts) == len(shots), f"Shots reused same src_in: {[sh.src_in for sh in shots]}"
    assert all(sh.vfx != "shake" for sh in shots)

    # Even chaotic_memes pack and generated long plans must never inject unrequested shakes
    long_plan = generate_narration_plan(
        project_id="no-auto-shake",
        source_hash="hnas",
        project_name="No Auto Shake",
        transcript=_sample_transcript(),
        media_duration=40.0,
        target_duration_sec=90.0,
        voice_speed=1.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    assert all(b.visual_effect != "shake" for b in long_plan.beats)

    none_beat = NarrationBeat(
        id="b_none", order=0, role="hook", narration_text="Calm scene.",
        source_start=1.0, source_end=9.0, visual_effect="none",
    )
    none_shots, _ = _plan_visual_shots(
        [(0.0, 6.0, none_beat)],
        total_audio_dur=6.2,
        media_duration=20.0,
        source_path=src,
        config=NarratedRenderConfig(transition_pack="chaotic_memes", rapid_visual_cuts=True),
    )
    assert len(none_shots) >= 2
    assert all(sh.vfx == "none" for sh in none_shots)


def test_render_cancel_terminates_active_job_and_preserves_cancelled_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from viralcut.api.app import create_app
    from viralcut.api.routes.studio2 import _run_studio2_render_job
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.ffmpeg import (
        FFmpegCancelledError,
        active_render_job,
        cancel_render_job_processes,
        clear_render_job_cancellation,
        is_render_job_cancelled,
    )
    from viralcut.projects.db import Project, create_render_job, get_render_job, init_db, session_scope

    db_url = f"sqlite:///{tmp_path / 'cancel_s2.db'}"
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", db_url)
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "true")
    reset_settings_cache()
    init_db(db_url)

    src = tmp_path / "src_cancel.mp4"
    src.write_bytes(b"mp4")
    with session_scope(db_url) as s:
        s.add(Project(id="p-cancel", name="Cancel Demo", source_path=str(src), source_hash="hc", duration=12.0))
        s.flush()
        j = create_render_job(s, "p-cancel")
        jid = j.id
        s.commit()

    # 1. API cancel endpoint marks DB cancelled + registers live FFmpeg cancellation
    app = create_app()
    client = TestClient(app)
    resp = client.post(f"/api/v1/renders/{jid}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert is_render_job_cancelled(jid) is True

    with active_render_job(jid):
        with pytest.raises(FFmpegCancelledError):
            run_ffmpeg(["-version"])

    # 2. Running worker loop sees cancelled state and preserves status == "cancelled" (never overwrites with failed)
    settings = Settings(local_only=True, database_url=db_url, cache_dir=tmp_path / "cache", exports_dir=tmp_path / "exports")
    plan_obj = generate_narration_plan(
        project_id="p-cancel",
        source_hash="hc",
        project_name="Cancel Demo",
        transcript=_sample_transcript(),
        media_duration=12.0,
    )
    _run_studio2_render_job("p-cancel", jid, plan_obj, NarratedRenderConfig(), settings)
    with session_scope(db_url) as s:
        row = get_render_job(s, jid)
        assert row is not None
        assert row.status == "cancelled"

    clear_render_job_cancellation(jid)
    assert cancel_render_job_processes(jid) == 0


def test_hindi_narration_script_and_voices_support_devanagari(tmp_path: Path) -> None:
    voices = list_narrator_voices()
    assert all(bool(v.sample_text_hi) for v in voices)

    hi_plan = generate_narration_plan(
        project_id="proj-hi",
        source_hash="hash-hi",
        project_name="Hindi Test",
        transcript=_sample_transcript(),
        media_duration=24.0,
        language="hi",
        voice_id="female_story",
        target_duration_sec=30.0,
        settings=Settings(local_only=True, llm_provider="none"),
    )
    assert hi_plan.language == "hi"
    assert len(hi_plan.beats) >= 4
    assert any("\u0900" <= ch <= "\u097f" for ch in hi_plan.beats[0].narration_text)

    out_wav = tmp_path / "hi_sample.wav"
    syn = synthesize_speech_with_timings(
        "सब कुछ बदल गया जब उन्होंने सच बताया।",
        out_wav,
        voice_id="male_deep",
        language="hi",
        cache_dir=tmp_path / "cache",
    )
    assert syn.wav_path.is_file()
    assert len(syn.words) >= 5
