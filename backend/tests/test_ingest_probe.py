"""Tests for ffprobe JSON parsing into :class:`MediaInfo`."""

from __future__ import annotations

import json

import pytest

from viralcut.ingest.probe import ProbeError, parse_probe_json, probe_media, probe_media_json


def _base_payload() -> dict[str, object]:
    return {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30000/1001",
                "r_frame_rate": "30000/1001",
            },
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "channels": 2,
                "channel_layout": "stereo",
            },
        ],
        "format": {"duration": "12.5"},
    }


def test_parse_basic_payload() -> None:
    info = parse_probe_json(_base_payload(), path="movie.mp4")
    assert info.path == "movie.mp4"
    assert info.duration == pytest.approx(12.5)
    assert info.width == 1920
    assert info.height == 1080
    assert info.codec == "h264"
    assert info.fps == pytest.approx(30000 / 1001, rel=1e-6)
    assert info.has_video is True
    assert info.has_audio is True
    assert info.audio_codec == "aac"
    assert info.audio_channels == 2
    assert info.channel_layout == "stereo"
    assert info.rotation == 0
    assert info.is_vfr is False


def test_parse_no_audio_payload() -> None:
    payload = _base_payload()
    payload["streams"] = [payload["streams"][0]]  # type: ignore[index]
    info = parse_probe_json(payload, path="silent.mp4")
    assert info.has_audio is False
    assert info.audio_codec is None
    assert info.channel_layout is None


def test_parse_rotation_from_tag() -> None:
    payload = _base_payload()
    video = payload["streams"][0]  # type: ignore[index]
    video["tags"] = {"rotate": "90"}  # type: ignore[index]
    info = parse_probe_json(payload, path="rotated.mp4")
    assert info.rotation == 90


def test_parse_rotation_from_display_matrix() -> None:
    payload = _base_payload()
    video = payload["streams"][0]  # type: ignore[index]
    video["side_data_list"] = [  # type: ignore[index]
        {"side_data_type": "Display Matrix", "rotation": -90}
    ]
    info = parse_probe_json(payload, path="rotated.mp4")
    assert info.rotation == 270


def test_parse_vfr_detection() -> None:
    payload = _base_payload()
    video = payload["streams"][0]  # type: ignore[index]
    video["r_frame_rate"] = "30/1"  # type: ignore[index]
    video["avg_frame_rate"] = "24000/1001"  # type: ignore[index]
    info = parse_probe_json(payload, path="vfr.mp4")
    assert info.is_vfr is True


def test_parse_missing_duration_falls_back_to_stream() -> None:
    payload = _base_payload()
    payload["format"] = {}
    payload["streams"][0]["duration"] = "7.0"  # type: ignore[index]
    info = parse_probe_json(payload, path="x.mp4")
    assert info.duration == pytest.approx(7.0)


def test_parse_4k_rotated_vfr_no_audio() -> None:
    payload = {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 3840,
                "height": 2160,
                "r_frame_rate": "60000/1001",
                "avg_frame_rate": "120000/1001",
                "side_data_list": [{"side_data_type": "Display Matrix", "rotation": 90}],
            }
        ],
        "format": {"duration": "60.0"},
    }
    info = parse_probe_json(payload, path="4k.mp4")
    assert info.width == 3840
    assert info.height == 2160
    assert info.rotation == 90
    assert info.is_vfr is True
    assert info.has_audio is False


def test_probe_media_uses_runner(tmp_path) -> None:
    """``probe_media`` parses runner stdout without invoking real ffprobe."""
    payload = _base_payload()

    class _Completed:
        stdout = json.dumps(payload)
        returncode = 0
        stderr = ""

    video = tmp_path / "v.mp4"
    video.write_bytes(b"not-a-real-video")
    info = probe_media(video, run=lambda args: _Completed())
    assert info.duration == pytest.approx(12.5)
    assert info.has_audio is True


def test_probe_media_json_raises_without_output(tmp_path) -> None:
    class _Empty:
        stdout = ""
        returncode = 0
        stderr = ""

    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    with pytest.raises(ProbeError):
        probe_media_json(video, run=lambda args: _Empty())


def test_probe_media_missing_file(tmp_path) -> None:
    with pytest.raises(ProbeError):
        probe_media(tmp_path / "missing.mp4", run=lambda args: None)
