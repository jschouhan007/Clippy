"""Regression tests covering fixes across transcript editing, proxy generation,
captions/FX alignment, framing modes, queue scheduling, and social ZIP bundling.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ffmpeg_available
from viralcut.api.app import create_app
from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.schemas import (
    CandidateClip,
    ClipEditInstruction,
    CropBox,
    CropStrategy,
    EditPlan,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    build_caption_track,
    caption_config_for_platform,
    render_ass,
)
from viralcut.editing.fx_render import build_caption_ass, build_ffmpeg_complex, sfx_requests
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    _escape_drawtext,
    render_clip,
)
from viralcut.editing.translator import translate_texts
from viralcut.fx.contracts import BleepCue, EditStyle, FreezeSpan, RateSegment, SfxCue, WarpPlan
from viralcut.fx.resolver import resolve_fx_scene
from viralcut.fx.warp import warp_segments
from viralcut.ingest.probe import probe_media
from viralcut.ingest.proxy import generate_proxy_video
from viralcut.intelligence.scoring_rules import RuleScorer
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db
from viralcut.publishing.social import create_social_export_zip
from viralcut.transcription.groq import transcribe_audio_groq
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.stage import PipelineContext


def test_put_transcript_updates_cache_without_500(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    init_db(tmp_db_url)
    app = create_app()
    client = TestClient(app)

    src = tmp_path / "vid.mp4"
    src.write_bytes(b"0")
    session_factory = get_session_factory(tmp_db_url)
    with session_factory() as s:
        proj = db_ops.create_project(s, name="T", source_path=str(src), source_hash="h_tr")
        pid = proj.id
        s.commit()

    settings = Settings(cache_dir=tmp_path / "cache", database_url=tmp_db_url)
    cache = StageCache(settings.resolved_cache_dir())
    ctx = PipelineContext(
        project_id=pid,
        source_path=src,
        source_hash="h_tr",
        cache=cache,
        database_url=tmp_db_url,
        settings=settings,
    )
    stage = TranscriptionStage(cache=cache, settings=settings, database_url=tmp_db_url)
    tr = Transcript(
        language="en",
        segments=[
            TranscriptSegment(
                id=0,
                start=0.0,
                end=2.0,
                text="Hello world",
                words=[
                    TranscriptWord(text="Hello", start=0.0, end=0.9),
                    TranscriptWord(text="world", start=1.0, end=1.9),
                ],
            )
        ],
    )
    cache.set(stage.cache_key(ctx), TranscriptResult(transcript=tr).as_dict())

    res = client.put(
        f"/api/v1/projects/{pid}/transcript",
        json={"segments": [{"id": 0, "text": "Edited hello"}]},
    )
    assert res.status_code == 200
    assert res.json()["segments_count"] == 1

    get_res = client.get(f"/api/v1/projects/{pid}/transcript")
    assert get_res.status_code == 200
    assert get_res.json()["segments"][0]["text"] == "Edited hello"


def test_real_proxy_generation_with_part_extension(tmp_path: Path, synthetic_video: Path) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    proxy_out = tmp_path / "proxy_720p.mp4"
    res = generate_proxy_video(synthetic_video, proxy_out, target_height=240)
    assert res == proxy_out
    assert proxy_out.is_file() and proxy_out.stat().st_size > 0
    m = probe_media(proxy_out)
    assert m.height == 240


def test_build_caption_ass_preserves_platform_preset_and_hook_toggle() -> None:
    track = build_caption_track(
        [TranscriptWord(text="win", start=0.0, end=0.6)], 0.0, 2.0
    )
    plan = EditPlan(
        source_hash="h",
        width=1920,
        height=1080,
        aspect_ratio="16:9",
        clips=[
            ClipEditInstruction(
                clip_id="c1",
                in_point=0.0,
                out_point=2.0,
                crop_strategy=CropStrategy.CENTER,
                crop_box=CropBox(x=0, y=0, width=1920, height=1080),
            )
        ],
    )
    tr = Transcript(
        language="en",
        segments=[
            TranscriptSegment(
                id=0,
                start=0.0,
                end=2.0,
                text="win big",
                words=[TranscriptWord(text="win", start=0.0, end=0.6)],
            )
        ],
    )
    scene = resolve_fx_scene(plan, plan.clips[0], tr, style=EditStyle.CLEAN, seed=1)
    assert (scene.width, scene.height) == (1920, 1080)

    cfg = caption_config_for_platform(
        CAPTION_PRESETS["hormozi"], 1920, 1080, font_name_override="Nirmala UI", brand_highlight_ass="&H00AA5500"
    )
    ass = build_caption_ass(scene, track, hook_title=None, config_override=cfg, allow_hook=False)
    assert "PlayResX: 1920" in ass
    assert "PlayResY: 1080" in ass
    assert "Nirmala UI" in ass
    assert "&H00AA5500&" in ass
    assert "Style: HookTitle" not in ass


def test_karaoke_ass_bridges_midline_pauses_without_overlap() -> None:
    words = [
        TranscriptWord(text="one", start=0.0, end=0.25),
        TranscriptWord(text="two", start=0.45, end=0.70),  # 0.20s pause inside line
    ]
    cfg = CAPTION_PRESETS["karaoke_yellow"]
    track = build_caption_track(words, 0.0, 2.0, config=cfg)
    ass = render_ass(track, config=cfg, animation="pop", animation_intensity=0.8)
    # First word extends to 0.45 so subtitle does not blink off during the 0.2s gap
    assert "Dialogue: 0,0:00:00.00,0:00:00.45" in ass
    # Pop animation runs once on the first word line, not restarted on subsequent words
    dialogue_lines = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2
    assert "\\fscx" in dialogue_lines[0]
    assert "\\fscx" not in dialogue_lines[1]


def test_groq_no_duplicate_boundary_words(tmp_path: Path) -> None:
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")

    class _MockResp:
        status_code = 200

        def json(self):
            return {
                "language": "en",
                "segments": [
                    {"id": 0, "start": 0.0, "end": 1.0, "text": "Hello world"},
                    {"id": 1, "start": 1.0, "end": 2.0, "text": "again"},
                ],
                "words": [
                    {"word": "Hello", "start": 0.0, "end": 0.4},
                    {"word": "world", "start": 0.85, "end": 1.05},  # overlaps boundary
                    {"word": "again", "start": 1.2, "end": 1.8},
                ],
            }

    with patch("httpx.Client") as mock_cli:
        mock_cli.return_value.__enter__.return_value.post.return_value = _MockResp()
        tr = transcribe_audio_groq(wav, api_key="k")
    all_words = [w.text for s in tr.segments for w in s.words]
    assert all_words == ["Hello", "world", "again"]


def test_translator_normalizes_language_names_and_ollama() -> None:
    out, eng = translate_texts(["Hello"], "English", source_lang="en")
    assert eng == "identity"
    assert out == ["Hello"]


def test_blurred_fit_applies_visual_effect_and_exact_duration(
    tmp_path: Path, synthetic_video: Path
) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    out_mp4 = tmp_path / "blurred_fx.mp4"
    req = ClipRenderRequest(
        clip_id="bf",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        crop_strategy=CropStrategy.PAD,
        crop_box=CropBox(x=0, y=0, width=320, height=240),
        output_path=out_mp4,
        visual_effect="noir",
        framing_mode="blurred_fit",
    )
    res = render_clip(req, config=RenderConfig(visual_effect="noir", thumbnail=False, burn_captions=False))
    assert any("hue=s=0" in a for a in res.command)
    m = probe_media(out_mp4)
    assert (m.width, m.height) == (1080, 1920)
    # Exact 1.0s clip without +0.25s tail leak
    assert abs(m.duration - 1.0) < 0.15


def test_drawtext_apostrophe_and_watermark_underscores(tmp_path: Path) -> None:
    assert "'" not in _escape_drawtext("DON'T STOP")
    logo = tmp_path / "wm.png"
    logo.write_bytes(b"png")
    cfg = RenderConfig(watermark_path=logo, watermark_position="bottom_left")
    wm = cfg.resolved_watermark()
    assert wm is not None and wm.position == "bottom-left"


def test_bleep_mutes_speech_and_warp_splits_freeze_inside_rate() -> None:
    warp = WarpPlan(
        rate_segments=[RateSegment(e_start=0.0, e_end=4.0, rate=1.5)],
        freezes=[FreezeSpan(at_e=2.0, hold_f=0.5)],
    )
    segs = warp_segments(warp, 4.0)
    assert [(s.e_start, s.e_end, s.hold_f) for s in segs] == [
        (0.0, 2.0, 0.0),
        (2.0, 2.0, 0.5),
        (2.0, 4.0, 0.0),
    ]

    from viralcut.fx.contracts import FxScene

    scene = FxScene(
        scene_id="b1",
        duration_e=4.0,
        duration_f=4.5,
        warp=warp,
        cues=[
            BleepCue(cue_id="bl", clock="E", start=1.0, end=1.4),
            SfxCue(cue_id="sx", clock="E", start=3.0, params={"sample": "pop"}),
        ],
    )
    hits = sfx_requests(scene)
    # E=3.0 under 1.5x + 0.5s freeze at 2.0 => F = 3.0/1.5 + 0.5 = 2.5s
    assert hits[0].start_f == pytest.approx(2.5, abs=1e-4)
    g = build_ffmpeg_complex(scene, has_audio=True)
    assert "volume=0:enable=" in g.filter_complex


def test_social_export_zip_packages_ab_sibling_subtitles(tmp_path: Path) -> None:
    mp4 = tmp_path / "ab_1_abc.mp4"
    mp4.write_bytes(b"mp4")
    mp4.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    zpath = tmp_path / "bundle.zip"
    create_social_export_zip(zip_path=zpath, project_name="Demo", output_paths=[str(mp4)])
    with zipfile.ZipFile(zpath) as zf:
        names = zf.namelist()
    assert "ab_1_abc.mp4" in names
    assert "captions/ab_1_abc.srt" in names


def test_rule_scorer_continuation_opener_penalty() -> None:
    scorer = RuleScorer()
    c_cont = CandidateClip(id="1", start=0.0, end=20.0, text="And then we decided to leave town today.")
    c_hook = CandidateClip(id="2", start=0.0, end=20.0, text="Here's why nobody talks about this secret!")
    assert scorer.score(c_hook).combined > scorer.score(c_cont).combined
