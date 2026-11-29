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


def test_trending_caption_presets_visual_effects_and_creator_presets() -> None:
    from viralcut.editing.fx_render import GRADE_EFFECTS
    from viralcut.editing.presets import BUILTIN_PRESETS
    from viralcut.editing.render import VISUAL_EFFECTS

    words = [
        TranscriptWord(text="build", start=0.0, end=0.4),
        TranscriptWord(text="money", start=0.4, end=0.9),
    ]
    for style_id in (
        "tiktok_pop",
        "hormozi_pill",
        "beast_slam",
        "neon_cyber",
        "neon_lime",
        "glass_box",
        "serif_editorial",
        "creator_mint",
        "fire_gradient",
        "retro_arcade",
    ):
        cfg = CAPTION_PRESETS[style_id]
        track = build_caption_track(words, 0.0, 2.0, config=cfg)
        ass = render_ass(track, config=cfg)
        assert f",{cfg.font_name}," in ass
        assert "\\fscx" in ass

    assert ",3,10,0," in render_ass(
        build_caption_track(words, 0.0, 2.0, config=CAPTION_PRESETS["hormozi_pill"]),
        config=CAPTION_PRESETS["hormozi_pill"],
    )

    for fx_key in ("neon_punch", "teal_orange", "golden_hour", "dreamy_soft", "high_contrast", "kodak_film"):
        assert fx_key in VISUAL_EFFECTS
        assert fx_key in GRADE_EFFECTS

    for pid, preset in BUILTIN_PRESETS.items():
        assert preset.caption_style in CAPTION_PRESETS, pid
        assert preset.visual_effect in VISUAL_EFFECTS, pid


def test_face_tracker_precision_and_false_positive_immunity() -> None:
    import numpy as np
    from viralcut.vision.crop_planner import plan_shot_crop
    from viralcut.vision.face_tracker import _DecodedSample, _choose_protected_tracks_for_shot
    from viralcut.vision.tracker import ByteStyleTracker, Detection, detect_faces_multi

    # 1. Mid-confidence angled face (0.55..0.68) still spawns a primary track cleanly
    tracker = ByteStyleTracker(max_gap_s=0.45)
    tmap = tracker.update(
        [Detection(x=300, y=180, width=120, height=130, confidence=0.58, kind="face", source="yunet")],
        t=0.0, frame_id=0, scene_id=0,
    )
    assert len(tmap) == 1

    # 2. Small noisy background object / non-face track does NOT inflate single speaker into wide group
    samples = [
        _DecodedSample(frame_id=i, t_rel=i * 0.125, frame=np.zeros((2, 2, 3), dtype=np.uint8), gray=np.zeros((2, 2), dtype=np.uint8), cut_is_change=False, scene_id=0)
        for i in range(8)
    ]
    main_det = Detection(x=200, y=150, width=180, height=190, confidence=0.92, kind="face", source="yunet")
    tiny_noise = Detection(x=1600, y=160, width=70, height=70, confidence=0.60, kind="face", source="yunet")
    shot_tracks = [{1: main_det, **({2: tiny_noise} if i in (1, 2) else {})} for i in range(8)]
    req, _, _, is_group = _choose_protected_tracks_for_shot(
        samples, shot_tracks, [{} for _ in range(8)], [0.5] * 8,
        source_width=1920, source_height=1080, crop_width=608, crop_height=1080,
    )
    assert is_group is False
    assert all(r == [1] for r in req)

    # 3. Brisk single-speaker pan keeps cropped layout cleanly (does not dump to padded_motion_limit)
    times = [i * 0.125 for i in range(16)]
    unions = [(int(200 + i * 75), 140, int(440 + i * 75), 420) for i in range(16)]
    prefs = [((u[0] + u[2]) / 2.0, (u[1] + u[3]) / 2.0) for u in unions]
    sol = plan_shot_crop(
        shot_id=0, scene_id=0, start_t=0.0, end_t=2.0,
        sample_times=times, protected_unions=unions, preferred_centers=prefs,
        source_width=1920, source_height=1080, crop_width=608, crop_height=1080,
    )
    assert sol.layout == "crop"
    assert sol.validation_passed is True

    # 4. detect_faces_multi(allow_haar=False) returns [] cleanly on blank frame without Haar false-positives
    assert detect_faces_multi(np.zeros((360, 640, 3), dtype=np.uint8), allow_haar=False) == []

    # 5. Tight single close-up on wide cinemascope frame (452px vertical crop) stays cropped, not padded
    closeup_samples = [
        _DecodedSample(frame_id=i, t_rel=i * 0.16, frame=np.zeros((2, 2, 3), dtype=np.uint8), gray=np.zeros((2, 2), dtype=np.uint8), cut_is_change=False, scene_id=0)
        for i in range(6)
    ]
    from viralcut.vision.crop_planner import expand_face_to_protected_head
    hb = expand_face_to_protected_head(650, 120, 480, 520, 1920, 804, kind="face", track_id=1)
    assert hb.width > 452
    max_pw = 452 - 8
    nx = max(0, min(1920 - max_pw, int(round(hb.center_x - max_pw / 2.0))))
    sol_cu = plan_shot_crop(
        shot_id=0, scene_id=0, start_t=0.0, end_t=1.0,
        sample_times=[s.t_rel for s in closeup_samples],
        protected_unions=[(nx, hb.y, nx + max_pw, min(804, hb.y + 796)) for _ in closeup_samples],
        preferred_centers=[(hb.center_x, hb.center_y) for _ in closeup_samples],
        source_width=1920, source_height=804, crop_width=452, crop_height=804,
    )
    assert sol_cu.layout == "crop"
    assert sol_cu.validation_passed is True

    # 6. Nested/concentric face boxes on the same subject merge via IoMin instead of spawning duplicate tracks
    from viralcut.vision.tracker import _nms_detections

    concentric = [
        Detection(x=1115, y=0, width=582, height=608, confidence=0.80, kind="face", source="yunet_hr"),
        Detection(x=1114, y=177, width=315, height=299, confidence=0.55, kind="face", source="yunet_hr"),
    ]
    assert len(_nms_detections(concentric)) == 1

    # 7. Fast-moving small face (e.g. 42px face shifting 165px in 0.16s) stays on ONE persistent track ID
    fast_tracker = ByteStyleTracker(max_gap_s=0.45)
    t0_map = fast_tracker.update(
        [Detection(x=250, y=260, width=42, height=50, confidence=0.82, kind="face", source="yunet")],
        t=0.0, frame_id=0, scene_id=0, source_diag=2080.0,
    )
    t1_map = fast_tracker.update(
        [Detection(x=415, y=262, width=42, height=50, confidence=0.84, kind="face", source="yunet")],
        t=0.16, frame_id=5, scene_id=0, source_diag=2080.0,
    )
    assert list(t0_map.keys()) == list(t1_map.keys()) == [1]


def test_caption_font_size_override_and_cache_params(tmp_path: Path) -> None:
    """Custom caption_font_size overrides theme defaults cleanly and invalidates RenderStage cache."""
    from viralcut.editing.stage import RenderStage

    base = CAPTION_PRESETS["tiktok_pop"]
    cfg_vertical = caption_config_for_platform(base, 1080, 1920, font_size_override=72)
    assert cfg_vertical.font_size == 72

    cfg_landscape = caption_config_for_platform(base, 1920, 1080, font_size_override=72)
    assert cfg_landscape.font_size == int(72 * 0.85)

    cfg_clamped = caption_config_for_platform(base, 1080, 1920, font_size_override=200)
    assert cfg_clamped.font_size == 120

    db_url = f"sqlite:///{tmp_path / 'test.db'}"
    settings = Settings(app_data_dir=tmp_path / "app", cache_dir=tmp_path / "cache", database_url=db_url)
    cache = StageCache(tmp_path / "cache")
    src = tmp_path / "src.mp4"
    src.write_bytes(b"0")
    ctx = PipelineContext(
        project_id="p_font",
        source_path=src,
        source_hash="h_font",
        cache=cache,
        database_url=db_url,
        settings=settings,
    )
    stage = RenderStage(
        cache=cache,
        settings=settings,
        database_url=db_url,
        caption_font_size=68,
    )
    assert stage.cache_params(ctx)["caption_font_size"] == 68


def test_needs_web_proxy_and_fast_upload_hash_and_sequential_scenes(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify 720p H.264 MP4 skips proxy, inline SHA-256 upload matches disk hash, and /scenes is sequential."""
    import cv2
    import numpy as np
    from types import SimpleNamespace
    from viralcut.api.deps import get_current_settings
    from viralcut.api.routes.projects import _needs_web_proxy
    from viralcut.core.hashing import hash_file

    assert _needs_web_proxy(Path("clip.mp4"), SimpleNamespace(height=720, codec="h264")) is False
    assert _needs_web_proxy(Path("clip.mp4"), SimpleNamespace(height=1080, codec="h264")) is True
    assert _needs_web_proxy(Path("clip.mkv"), SimpleNamespace(height=720, codec="h264")) is True
    assert _needs_web_proxy(Path("clip.mp4"), SimpleNamespace(height=720, codec="vp9")) is True

    # Build a small real MP4 file using OpenCV for /assets upload + /scenes verification
    vid_path = tmp_path / "sample.mp4"
    writer = cv2.VideoWriter(str(vid_path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (320, 180))
    for i in range(25):
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        frame[:, :] = (20, 20, 20) if i < 12 else (220, 220, 220)
        writer.write(frame)
    writer.release()
    assert vid_path.is_file() and vid_path.stat().st_size > 0

    proj_dir = tmp_path / "projects"
    cache_dir = tmp_path / "cache"
    exports_dir = tmp_path / "exports"
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(proj_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(exports_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    init_db(tmp_db_url)

    custom_settings = Settings(
        app_data_dir=tmp_path / "app",
        projects_dir=proj_dir,
        cache_dir=cache_dir,
        exports_dir=exports_dir,
        database_url=tmp_db_url,
    )
    app = create_app()
    app.dependency_overrides[get_current_settings] = lambda: custom_settings
    client = TestClient(app)

    proj_resp = client.post("/api/v1/projects", json={"name": "Fast Ingest Test"})
    assert proj_resp.status_code == 201
    proj_id = proj_resp.json()["id"]

    with open(vid_path, "rb") as fh:
        up_resp = client.post(
            f"/api/v1/projects/{proj_id}/assets",
            files={"file": ("sample.mp4", fh, "video/mp4")},
        )
    assert up_resp.status_code == 200
    body = up_resp.json()
    assert body["status"] == "ready"
    assert body["progress"] == 1.0
    assert body["source_hash"] == hash_file(Path(body["source_path"]))

    scenes_resp = client.get(f"/api/v1/projects/{proj_id}/scenes")
    assert scenes_resp.status_code == 200
    scenes_data = scenes_resp.json()
    assert scenes_data["scene_count"] >= 1
    assert isinstance(scenes_data["scenes"], list)


def test_strict_under_1min_enforcement(tmp_path: Path) -> None:
    """When strict_under_1min=True, candidates, EditPlan, and FFmpeg -t never reach 60.0s."""
    from viralcut.editing.render import _build_command
    from viralcut.editing.stage import RenderStage
    from viralcut.intelligence.stage import CandidateStage, RankResult, RankStage

    db_url = f"sqlite:///{tmp_path / 'strict.db'}"
    cache = StageCache(tmp_path / "cache")
    src = tmp_path / "src.mp4"
    src.write_bytes(b"0")

    # 1. CandidateStage bounds with 60s target + strict_under_1min=True vs False
    ctx_off = PipelineContext(
        project_id="p_strict",
        source_path=src,
        source_hash="h_strict",
        cache=cache,
        database_url=db_url,
        settings=Settings(target_clip_duration=60.0, strict_under_1min=False),
    )
    ctx_on = PipelineContext(
        project_id="p_strict",
        source_path=src,
        source_hash="h_strict",
        cache=cache,
        database_url=db_url,
        settings=Settings(target_clip_duration=60.0, strict_under_1min=True),
    )
    cand_stage = CandidateStage(cache=cache, database_url=db_url)
    assert cand_stage._candidate_config(ctx_off).resolved_max() == 80.0
    strict_cfg = cand_stage._candidate_config(ctx_on)
    assert strict_cfg.resolved_max() <= 58.5
    assert strict_cfg.target_duration is not None and strict_cfg.target_duration <= 55.0
    assert cand_stage.cache_key(ctx_on) != cand_stage.cache_key(ctx_off)

    rank_stage = RankStage(cache=cache, database_url=db_url)
    assert rank_stage.cache_key(ctx_on) != rank_stage.cache_key(ctx_off)

    # 2. RenderStage clamps oversized 75s candidate to <= 59.0s and sets max_duration=59.2 on RenderConfig
    long_cand = CandidateClip(id="cand-long", start=5.0, end=80.0, text="Long clip", scores={"final": 0.9})
    ctx_on.artifacts["rank"] = RankResult(candidates=[long_cand])
    r_stage = RenderStage(
        cache=cache,
        settings=ctx_on.settings,
        database_url=db_url,
        strict_under_1min=True,
    )
    plan = r_stage._resolve_plan(ctx_on, cache)
    assert len(plan.clips) == 1
    assert (plan.clips[0].out_point - plan.clips[0].in_point) <= 59.0
    cfg = r_stage._render_config()
    assert cfg.max_duration == 59.2

    # 3. _build_command clamps FFmpeg -t strictly below 60.0s even if request.duration > 60s
    req = ClipRenderRequest(
        clip_id="cand-long",
        index=0,
        source_path=src,
        in_point=5.0,
        out_point=80.0,
        crop_strategy=CropStrategy.CENTER,
        output_path=tmp_path / "out.mp4",
    )
    cmd = _build_command(req, cfg, output_path=tmp_path / "out.part.mp4", ffmpeg_path="ffmpeg")
    t_idx = cmd.index("-t")
    assert float(cmd[t_idx + 1]) < 60.0
