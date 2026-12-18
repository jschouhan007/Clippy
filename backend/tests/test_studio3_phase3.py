"""Phase 3 tests for Studio 3: Script Writer presets, 3-5 hooks, EN/HI/Hinglish, TTS pitch/dict & routes."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.api.deps import get_current_settings
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.tts import SynthesizedSpeech
from viralcut.studio3 import scriptwriter as s3_script
from viralcut.studio3 import voice as s3_voice
from viralcut.studio3.schemas import (
    AnalysisDocument,
    PanelAnalysis,
    PanelDialogueLine,
    PanelRecord,
    SeriesBible,
    StoryCharacter,
    StoryEvent,
    StorySummary,
    Studio3Job,
    Studio3PresetId,
)
from viralcut.studio3.storage import (
    create_studio3_job,
    get_studio3_job_dirs,
    load_series_bible,
    load_studio3_job,
    save_analysis,
    save_series_bible,
    save_story,
    save_studio3_job,
)


def _test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_data_dir=tmp_path / "app_data",
        cache_dir=tmp_path / "cache",
        temp_dir=tmp_path / "temp",
        log_dir=tmp_path / "logs",
        projects_dir=tmp_path / "projects",
        exports_dir=tmp_path / "exports",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        local_only=True,
        worker_enabled=False,
    )


def _write_tone_wav(path: Path, duration_sec: float = 0.45, sample_rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1200, int(duration_sec * sample_rate))
    t = np.arange(n_frames, dtype=np.float32) / float(sample_rate)
    samples = (0.25 * np.sin(2.0 * math.pi * 220.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())


def _seed_analyzed_job(tmp_path: Path, cfg: Settings, job_id: str = "s3_p3_test") -> Studio3Job:
    job = create_studio3_job(
        Studio3Job(job_id=job_id, name="Shadow Gate Ch 1"),
        cfg,
    )
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    panels: list[PanelRecord] = []
    panel_analyses: list[PanelAnalysis] = []
    for idx in range(6):
        pid = f"p{idx + 1:03d}"
        img_path = dirs.panels_dir / f"{pid}.jpg"
        img_path.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF")
        panels.append(
            PanelRecord(
                id=pid,
                order=idx,
                filename=f"{pid}.jpg",
                raw_path=str(img_path),
                panel_path=str(img_path),
                width=800,
                height=1100,
                kept=True,
                is_hero=(idx in {0, 4}),
                visual_score=9.0 if idx in {0, 4} else 6.5,
                panel_category="high_graphic" if idx == 4 else "dialogue",
            )
        )
        panel_analyses.append(
            PanelAnalysis(
                panel_id=pid,
                text=[PanelDialogueLine(speaker="Jin", line=f"Dialogue line {idx + 1} inside the dungeon.")],
                action=f"Panel {idx + 1} action beat shifts sharply.",
                emotion="shock" if idx == 4 else "intense",
                importance=9 if idx in {0, 4} else 6,
                confidence=0.92,
                visual_quality=9.0 if idx == 4 else 7.0,
                panel_category="high_graphic" if idx == 4 else "dialogue",
                is_complete_panel=True,
            )
        )

    job.panels = panels
    job.panels_sliced = True
    job.has_analysis = True
    job.has_story = True
    save_studio3_job(job, cfg)

    save_analysis(
        job.job_id,
        AnalysisDocument(job_id=job.job_id, generator="test", panels=panel_analyses, hero_panel_ids=["p001", "p005"]),
        cfg,
    )
    save_story(
        job.job_id,
        StorySummary(
            job_id=job.job_id,
            title="Shadow Gate",
            chapter="Ch. 1",
            series_slug="shadow-gate",
            summary="Everyone mocked Jin inside the collapsed gate until the obsidian blade chose him.",
            characters=[StoryCharacter(name="Jin", role="protagonist", look="dark coat")],
            events=[
                StoryEvent(order=1, panel_ids=["p001", "p002"], summary="Ambush at the gate entrance.", emotion="intense"),
                StoryEvent(order=2, panel_ids=["p003", "p004"], summary="Allies betray him near the altar.", emotion="anger"),
                StoryEvent(order=3, panel_ids=["p005", "p006"], summary="The dormant shadow blade awakens.", emotion="shock"),
            ],
            conflict="Jin is left behind to hold off the monster wave alone.",
            twist="The cursed obsidian altar bows to Jin instead of consuming him.",
            cliffhanger="A towering crimson portal tears open above the guild master.",
            generator="test",
        ),
        cfg,
    )
    save_series_bible(
        SeriesBible(
            series_slug="shadow-gate",
            title="Shadow Gate",
            characters=[StoryCharacter(name="Jin", role="protagonist")],
            pronunciation_dict={"Jin": "Jean"},
        ),
        cfg,
    )
    return job


@pytest.mark.parametrize(
    "preset",
    ["recap_narrator", "pov", "villain", "hype", "emotional", "comedy", "mystery"],
)
def test_generate_script_all_presets_hooks_and_languages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preset: Studio3PresetId
) -> None:
    cfg = _test_settings(tmp_path)
    job = _seed_analyzed_job(tmp_path, cfg, f"s3_preset_{preset}")
    monkeypatch.setattr(s3_script, "_call_script_llm", lambda **kwargs: None)

    lang = "hi" if preset == "emotional" else ("hinglish" if preset == "comedy" else "en")
    script = s3_script.generate_studio3_script(
        job.job_id,
        preset=preset,
        target_duration_sec=45,
        language=lang,
        loop_ending=(preset == "mystery"),
        settings=cfg,
    )
    assert script.preset == preset
    assert script.language == lang
    assert 3 <= len(script.hook_options) <= 5
    assert len(script.lines) >= 4
    assert script.lines[0].role == "hook"
    assert all(len(line.panel_ids) >= 1 for line in script.lines)
    assert script.pronunciation_dict.get("Jin") == "Jean"
    if preset == "mystery":
        assert script.loop_ending is True
        assert script.lines[-1].role == "loop"

    reloaded_job = load_studio3_job(job.job_id, cfg)
    assert reloaded_job is not None
    assert reloaded_job.has_script is True


def test_part_splitter_and_single_line_regen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _test_settings(tmp_path)
    job = _seed_analyzed_job(tmp_path, cfg, "s3_parts_regen")
    monkeypatch.setattr(s3_script, "_call_script_llm", lambda **kwargs: None)

    part1 = s3_script.generate_studio3_script(
        job.job_id, preset="recap_narrator", part_index=1, total_parts=2, settings=cfg
    )
    part2 = s3_script.generate_studio3_script(
        job.job_id, preset="recap_narrator", part_index=2, total_parts=2, settings=cfg
    )
    assert part1.part_index == 1 and part1.total_parts == 2
    assert part2.part_index == 2 and part2.total_parts == 2
    p1_pids = {pid for b in part1.lines for pid in b.panel_ids}
    p2_pids = {pid for b in part2.lines for pid in b.panel_ids}
    assert p1_pids.isdisjoint(p2_pids)

    target_line = part2.lines[1]
    untouched_before = part2.lines[0].text

    monkeypatch.setattr(
        s3_script,
        "_call_script_llm",
        lambda **kwargs: (
            s3_script._RawSingleLineOut(
                text="Nobody noticed the blood rune glowing beneath Jin's boots.",
                emotion="shock",
            ),
            "groq",
        ),
    )
    updated = s3_script.regenerate_studio3_line(
        job.job_id, target_line.id, instruction="Make it darker", settings=cfg
    )
    assert updated.lines[0].text == untouched_before
    assert "blood rune" in updated.lines[1].text


def test_pronunciation_dict_and_language_filtered_voices() -> None:
    spoken = s3_voice.apply_pronunciation_dict(
        "Sung Jinwoo spoke to Jin at the Igris gate.",
        {"Sung": "Soong", "Sung Jinwoo": "Soong Jin-woo", "Igris": "Ee-grees"},
    )
    assert spoken == "Soong Jin-woo spoke to Jin at the Ee-grees gate."

    en_ids = {v["id"] for v in s3_voice.list_voices_for_language("en")}
    hi_ids = {v["id"] for v in s3_voice.list_voices_for_language("hi")}
    hinglish_ids = {v["id"] for v in s3_voice.list_voices_for_language("hinglish")}
    assert "male_british" in en_ids
    assert "male_british" in hinglish_ids
    assert "male_british" not in hi_ids
    assert "male_deep" in hi_ids and "female_story" in hi_ids


def test_voice_synthesis_pitch_shift_cache_and_merged_mix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _test_settings(tmp_path)
    job = _seed_analyzed_job(tmp_path, cfg, "s3_voice_synth")
    monkeypatch.setattr(s3_script, "_call_script_llm", lambda **kwargs: None)
    script = s3_script.generate_studio3_script(job.job_id, preset="hype", settings=cfg)

    calls: list[str] = []

    def _fake_tts(text: str, out_wav: Path, **kwargs):
        calls.append(text)
        _write_tone_wav(out_wav, duration_sec=0.45)
        words = text.split() or ["word"]
        step = 0.45 / len(words)
        timings = [
            TranscriptWord(text=w, start=round(i * step, 3), end=round((i + 1) * step, 3), confidence=0.9)
            for i, w in enumerate(words)
        ]
        return SynthesizedSpeech(
            wav_path=out_wav,
            duration=0.45,
            words=timings,
            voice_id=kwargs.get("voice_id", "male_deep"),
            provider_id="kokoro_local",
            model_id="kokoro-v1.0",
            timing_kind="provider_exact",
        )

    monkeypatch.setattr(s3_voice, "synthesize_speech_with_timings", _fake_tts)

    # Test pitch shift + pronunciation dict + merged mix
    voiced = s3_voice.synthesize_script_lines(
        job.job_id,
        voice_id="male_deep",
        voice_engine="kokoro_local",
        voice_speed=1.05,
        voice_pitch_semitones=-2.0,
        pronunciation_dict={"Jin": "Jean"},
        settings=cfg,
    )
    assert voiced.preview_audio_path is not None
    assert Path(voiced.preview_audio_path).exists()
    assert voiced.total_audio_duration > 0.5
    assert all(b.audio_path and Path(b.audio_path).exists() for b in voiced.lines)
    assert all(b.timing_kind == "provider_exact" for b in voiced.lines)
    assert any("Jean" in spoken for spoken in calls)
    # Visible script text stays untouched even though pronunciation dictionary fired for TTS
    assert any("Jin" in b.text for b in voiced.lines)

    # Repeating the exact synthesis uses cache (zero new TTS provider calls)
    before_calls = len(calls)
    s3_voice.synthesize_script_lines(
        job.job_id,
        voice_id="male_deep",
        voice_engine="kokoro_local",
        voice_speed=1.05,
        voice_pitch_semitones=-2.0,
        pronunciation_dict={"Jin": "Jean"},
        settings=cfg,
    )
    assert len(calls) == before_calls


def test_phase3_fastapi_routes_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _test_settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", cfg.database_url)
    reset_settings_cache()

    job = _seed_analyzed_job(tmp_path, cfg, "s3_api_p3")
    monkeypatch.setattr(s3_script, "_call_script_llm", lambda **kwargs: None)

    def _fake_tts(text: str, out_wav: Path, **kwargs):
        _write_tone_wav(out_wav, duration_sec=0.38)
        timings = [TranscriptWord(text=text or "line", start=0.0, end=0.38, confidence=0.9)]
        return SynthesizedSpeech(
            wav_path=out_wav,
            duration=0.38,
            words=timings,
            voice_id=kwargs.get("voice_id", "male_deep"),
            provider_id="kokoro_local",
            model_id="kokoro-v1.0",
            timing_kind="provider_exact",
        )

    monkeypatch.setattr(s3_voice, "synthesize_speech_with_timings", _fake_tts)

    app = create_app()
    app.dependency_overrides[get_current_settings] = lambda: cfg
    try:
        with TestClient(app) as client:
            # 1. Language-filtered voices
            r_voices = client.get("/api/v1/studio3/voices?language=hi")
            assert r_voices.status_code == 200
            v_data = r_voices.json()
            assert all("hi" in v["supported_languages"] for v in v_data["voices"])
            assert len(v_data["engines"]) >= 3

            # 2. Voice preview returns real RIFF WAV
            r_prev = client.post(
                "/api/v1/studio3/voices/male_deep/preview",
                json={"language": "en", "speed": 1.1, "pitch_semitones": 1.0, "tts_provider": "kokoro_local"},
            )
            assert r_prev.status_code == 200
            assert r_prev.headers["content-type"].startswith("audio/wav")
            assert r_prev.content[:4] == b"RIFF"

            # 3. Generate script
            r_gen = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/script/generate",
                json={"preset": "villain", "target_duration_sec": 30, "language": "en"},
            )
            assert r_gen.status_code == 200
            script_payload = r_gen.json()["script"]
            assert len(script_payload["hook_options"]) >= 3
            first_line_id = script_payload["lines"][0]["id"]

            # 4. Edit script + pronunciation dictionary persistence to series bible
            script_payload["pronunciation_dict"]["Obsidian"] = "Ob-sid-ee-an"
            r_put = client.put(f"/api/v1/studio3/jobs/{job.job_id}/script", json=script_payload)
            assert r_put.status_code == 200
            bible = load_series_bible("shadow-gate", cfg)
            assert bible is not None
            assert bible.pronunciation_dict.get("Obsidian") == "Ob-sid-ee-an"

            # 5. Single-line regen
            r_regen = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/script/lines/{first_line_id}/regenerate",
                json={"instruction": "Punchier opening"},
            )
            assert r_regen.status_code == 200

            # 6. Single-line voice synth + audio streaming route
            r_synth = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/voice/synthesize",
                json={"line_ids": [first_line_id], "voice_id": "male_deep", "voice_engine": "kokoro_local"},
            )
            assert r_synth.status_code == 200
            synth_script = r_synth.json()["script"]
            assert synth_script["preview_audio_path"] is not None

            r_audio = client.get(f"/api/v1/studio3/jobs/{job.job_id}/audio/preview_mix.wav")
            assert r_audio.status_code == 200
            assert r_audio.headers["content-type"].startswith("audio/wav")
            assert r_audio.content[:4] == b"RIFF"
    finally:
        reset_settings_cache()
