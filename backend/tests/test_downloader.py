"""Tests for video downloading via yt-dlp and the /from-url API endpoint."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import app
from viralcut.api.deps import get_current_settings, get_db
from viralcut.core.config import Settings
from viralcut.core.schemas import MediaInfo
from viralcut.ingest.downloader import (
    DownloadedVideo,
    DownloaderError,
    ProbedVideoUrl,
    build_ydl_ssl_opts,
    download_video,
    probe_video_url,
    validate_video_url,
)
from viralcut.projects.db import get_session_factory, init_db


def test_validate_video_url() -> None:
    assert validate_video_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is True
    assert validate_video_url("https://youtu.be/dQw4w9WgXcQ") is True
    assert validate_video_url("https://youtube.com/shorts/30abcdef") is True
    assert validate_video_url("https://vimeo.com/123456789") is True
    assert validate_video_url("http://commondatastorage.googleapis.com/video.mp4") is True
    assert validate_video_url("") is False
    assert validate_video_url("not a url") is False


def test_download_video_rejects_invalid_url(tmp_path: Path) -> None:
    with pytest.raises(DownloaderError, match="Invalid video URL"):
        download_video("invalid-url-string", tmp_path)


def test_build_ydl_ssl_opts_secure_default() -> None:
    """With no bundle/insecure and trust store active, add no unsafe options."""
    assert build_ydl_ssl_opts(Settings(), trust_store_active=True) == {}
    # Without the trust store and no certifi fallback -> still safe (defaults).
    assert (
        build_ydl_ssl_opts(
            Settings(), trust_store_active=False, certifi_fallback=False
        )
        == {}
    )


def test_build_ydl_ssl_opts_uses_ca_bundle(tmp_path: Path) -> None:
    bundle = tmp_path / "corp-root-ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    opts = build_ydl_ssl_opts(Settings(ytdlp_ca_bundle=bundle), trust_store_active=True)
    assert opts == {"ca_certs": str(bundle)}


def test_build_ydl_ssl_opts_insecure_disables_verification() -> None:
    opts = build_ydl_ssl_opts(Settings(ytdlp_insecure=True))
    assert opts == {"nocheckcertificate": True}


def test_build_ydl_ssl_opts_missing_bundle_falls_back(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.pem"
    opts = build_ydl_ssl_opts(
        Settings(ytdlp_ca_bundle=missing),
        trust_store_active=False,
        certifi_fallback=False,
    )
    assert opts == {}


def test_download_video_passes_ca_bundle_to_ytdlp(tmp_path: Path) -> None:
    """An explicit CA bundle must reach the yt-dlp options as ``ca_certs``."""
    fake_video = tmp_path / "source_abc123.mp4"
    fake_video.write_bytes(b"dummy mp4 data")
    bundle = tmp_path / "corp-root-ca.pem"
    bundle.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")

    fake_info = {"id": "abc123", "title": "T", "duration": 10.0}
    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = fake_info
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_ydl_instance
    mock_ctx.__exit__.return_value = None
    mock_cls = MagicMock(return_value=mock_ctx)

    with patch("yt_dlp.YoutubeDL", mock_cls):
        download_video(
            "https://www.youtube.com/watch?v=abc123",
            tmp_path,
            ca_bundle=bundle,
        )

    passed_opts = mock_cls.call_args.args[0]
    assert passed_opts["ca_certs"] == str(bundle)
    assert "nocheckcertificate" not in passed_opts


def test_download_video_insecure_sets_nocheckcertificate(tmp_path: Path) -> None:
    fake_video = tmp_path / "source_abc123.mp4"
    fake_video.write_bytes(b"dummy mp4 data")

    fake_info = {"id": "abc123", "title": "T", "duration": 10.0}
    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = fake_info
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_ydl_instance
    mock_ctx.__exit__.return_value = None
    mock_cls = MagicMock(return_value=mock_ctx)

    with patch("yt_dlp.YoutubeDL", mock_cls):
        download_video(
            "https://www.youtube.com/watch?v=abc123",
            tmp_path,
            insecure=True,
        )

    passed_opts = mock_cls.call_args.args[0]
    assert passed_opts["nocheckcertificate"] is True


def test_download_video_success_mocked(tmp_path: Path) -> None:
    fake_video = tmp_path / "source_abc123.mp4"
    fake_video.write_bytes(b"dummy mp4 data")

    fake_info = {
        "id": "abc123",
        "title": "Inspiring Interview with Expert",
        "duration": 184.5,
        "uploader": "Channel Name",
    }

    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = fake_info
    mock_ydl_context = MagicMock()
    mock_ydl_context.__enter__.return_value = mock_ydl_instance
    mock_ydl_context.__exit__.return_value = None

    with patch("yt_dlp.YoutubeDL", return_value=mock_ydl_context):
        result = download_video("https://www.youtube.com/watch?v=abc123", tmp_path)

    assert isinstance(result, DownloadedVideo)
    assert result.video_id == "abc123"
    assert result.title == "Inspiring Interview with Expert"
    assert result.duration == 184.5
    assert result.file_path == fake_video


def _authenticated_test_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    """Build an isolated, admin-authenticated TestClient over tmp_path."""
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.security import auth_rate_limiter

    db_path = tmp_path / "test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(db_url)
    session_factory = get_session_factory(db_url)

    test_settings = Settings(
        app_data_dir=tmp_path / "data",
        projects_dir=tmp_path / "projects",
        database_url=db_url,
        admin_email="admin@clipcat.ai",
        admin_password="AdminTestPass123!",
    )

    def _override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_settings] = lambda: test_settings
    client = TestClient(app)
    return client


def test_api_create_project_from_url_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        client = _authenticated_test_client(tmp_path, monkeypatch)
        response = client.post("/api/v1/projects/from-url", json={"url": "not-valid"})
        assert response.status_code == 400
        assert "Invalid video URL" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_api_create_project_from_url_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_file = tmp_path / "source_xyz789.mp4"
    fake_file.write_bytes(b"mock video content")

    fake_downloaded = DownloadedVideo(
        file_path=fake_file,
        title="Epic Tech Talk 2026",
        duration=120.0,
        source_url="https://youtube.com/watch?v=xyz789",
        video_id="xyz789",
    )

    fake_media = MediaInfo(
        path=str(fake_file),
        duration=120.0,
        width=1920,
        height=1080,
        fps=30.0,
        codec="h264",
        has_audio=True,
    )

    try:
        client = _authenticated_test_client(tmp_path, monkeypatch)
        with patch("viralcut.api.routes.projects.download_video", return_value=fake_downloaded):
            with patch("viralcut.api.routes.projects.probe_media", return_value=fake_media):
                res = client.post(
                    "/api/v1/projects/from-url",
                    json={"url": "https://www.youtube.com/watch?v=xyz789"},
                )

        assert res.status_code == 201
        data = res.json()
        # The endpoint now returns status="downloading" immediately and does
        # the actual download/probe in a background thread, so we only assert
        # that the project was created with the initial placeholder name and the
        # downloading status.
        assert data["status"] == "downloading"
        assert data["name"] == "Importing Video..."
        assert data["id"]  # project id is always returned
    finally:
        app.dependency_overrides.clear()


def test_probe_video_url_and_highest_quality_trim_download(tmp_path: Path) -> None:
    fake_info = {
        "id": "yt4k123",
        "title": "4K Podcast Episode",
        "duration": 960.0,
        "uploader": "ClipCat Studio",
        "thumbnail": "https://i.ytimg.com/vi/yt4k123/maxresdefault.jpg",
        "formats": [
            {"height": 720, "width": 1280, "vcodec": "avc1", "acodec": "mp4a", "ext": "mp4", "url": "https://cdn.example/720.mp4"},
            {"height": 2160, "width": 3840, "vcodec": "vp9", "acodec": "none", "ext": "webm"},
            {"height": 1440, "width": 2560, "vcodec": "vp9", "acodec": "none", "ext": "webm"},
        ],
    }
    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = fake_info
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_ydl_instance
    mock_ctx.__exit__.return_value = None
    mock_cls = MagicMock(return_value=mock_ctx)

    with patch("yt_dlp.YoutubeDL", mock_cls):
        probed = probe_video_url("https://www.youtube.com/watch?v=yt4k123")
    assert isinstance(probed, ProbedVideoUrl)
    assert probed.max_height == 2160
    assert "4K" in probed.best_quality_label
    assert probed.available_heights == (2160, 1440, 720)
    assert probed.preview_url == "https://cdn.example/720.mp4"

    fake_file = tmp_path / "source_yt4k123.mp4"
    fake_file.write_bytes(b"4k trimmed stream")
    with patch("yt_dlp.YoutubeDL", mock_cls):
        dl = download_video(
            "https://www.youtube.com/watch?v=yt4k123",
            tmp_path,
            trim_start=120.0,
            trim_end=300.0,
        )
    assert dl.file_path == fake_file
    assert dl.is_range_trimmed is True
    passed_opts = mock_cls.call_args.args[0]
    assert passed_opts["format"] == "bestvideo+bestaudio/best"
    assert "download_ranges" in passed_opts
    assert passed_opts.get("force_keyframes_at_cuts") is False


def test_trimmed_url_downloads_only_range_via_ffmpeg_no_full_download(tmp_path: Path) -> None:
    """Direct HTTP-range seeking must extract only the trimmed segment via -ss/-t + -c copy
    without ever calling yt-dlp download=True for the full video."""
    resolved_info = {
        "id": "yt4k999",
        "title": "4K Deep Dive",
        "duration": 1800.0,
        "width": 3840,
        "height": 2160,
        "requested_formats": [
            {
                "url": "https://cdn.example/v4k.webm",
                "protocol": "https",
                "ext": "webm",
                "vcodec": "vp9",
                "acodec": "none",
                "http_headers": {"User-Agent": "ClipCatTest"},
            },
            {
                "url": "https://cdn.example/aopus.webm",
                "protocol": "https",
                "ext": "webm",
                "vcodec": "none",
                "acodec": "opus",
            },
        ],
    }

    mock_ydl_instance = MagicMock()
    mock_ydl_instance.extract_info.return_value = resolved_info
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_ydl_instance
    mock_ctx.__exit__.return_value = None

    captured_cmds: list[list[str]] = []
    progress_updates: list[tuple[float, str]] = []

    class _FakeProc:
        def __init__(self, cmd: list[str], **_kwargs: object) -> None:
            captured_cmds.append(cmd)
            out_file = Path(cmd[-1])
            out_file.write_bytes(b"trimmed mkv bytes")
            self.stdout = MagicMock()
            self.stdout.readline = MagicMock(
                side_effect=[
                    "out_time_us=90000000\n",
                    "total_size=10485760\n",
                    "progress=continue\n",
                    "out_time_us=180000000\n",
                    "progress=end\n",
                    "",
                ]
            )
            self.stderr = MagicMock()
            self.stderr.read.return_value = ""
            self._polled = False

        def poll(self) -> int | None:
            return 0

        def wait(self, timeout: float | None = None) -> int:
            return 0

    fake_ffmpeg_bin = MagicMock()
    fake_ffmpeg_bin.path = Path("C:/ffmpeg/bin/ffmpeg.exe")

    with (
        patch("yt_dlp.YoutubeDL", return_value=mock_ctx),
        patch("viralcut.ingest.downloader.resolve_ffmpeg", return_value=fake_ffmpeg_bin),
        patch("viralcut.ingest.downloader.subprocess.Popen", side_effect=_FakeProc),
    ):
        dl = download_video(
            "https://www.youtube.com/watch?v=yt4k999",
            tmp_path,
            trim_start=120.0,
            trim_end=300.0,
            progress_callback=lambda pct, msg: progress_updates.append((pct, msg)),
        )

    # Full-video download (download=True) must never be called for our URL
    yt4k_calls = [
        c
        for c in mock_ydl_instance.extract_info.call_args_list
        if c.args and c.args[0] == "https://www.youtube.com/watch?v=yt4k999"
    ]
    assert len(yt4k_calls) == 1
    assert yt4k_calls[0].kwargs.get("download") is False
    assert dl.is_range_trimmed is True
    assert dl.file_path == tmp_path / "source_yt4k999.mkv"
    assert dl.file_path.is_file()

    our_cmds = [
        cmd
        for cmd in captured_cmds
        if cmd and "ffmpeg.exe" in cmd[0].lower() and "source_yt4k999" in cmd[-1]
    ]
    assert len(our_cmds) == 3
    stream_cmds = [cmd for cmd in our_cmds if "-ss" in cmd]
    mux_cmds = [cmd for cmd in our_cmds if "-ss" not in cmd]
    assert len(stream_cmds) == 2
    assert len(mux_cmds) == 1

    # Both split-stream range fetches must put -ss before -i for HTTP byte-range input seeking
    for cmd in stream_cmds:
        assert cmd.index("-ss") < cmd.index("-i")
        assert "-c" in cmd and cmd[cmd.index("-c") + 1] == "copy"
        assert "-threads" in cmd and cmd[cmd.index("-threads") + 1] == "1"

    mux_cmd = mux_cmds[0]
    assert "-c" in mux_cmd and mux_cmd[mux_cmd.index("-c") + 1] == "copy"
    assert "-f" in mux_cmd and mux_cmd[mux_cmd.index("-f") + 1] == "matroska"
    assert "-threads" in mux_cmd
    assert len(progress_updates) >= 2


def test_api_probe_url_and_trim_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        client = _authenticated_test_client(tmp_path, monkeypatch)
        probed_stub = ProbedVideoUrl(
            url="https://www.youtube.com/watch?v=yt4k123",
            title="4K Podcast Episode",
            duration=600.0,
            max_width=3840,
            max_height=2160,
            available_heights=(2160, 1080),
            best_quality_label="2160p (4K Ultra HD)",
        )
        with patch("viralcut.api.routes.projects.probe_video_url", return_value=probed_stub):
            res = client.post("/api/v1/projects/probe-url", json={"url": "https://www.youtube.com/watch?v=yt4k123"})
        assert res.status_code == 200
        assert res.json()["max_height"] == 2160

        bad_trim = client.post(
            "/api/v1/projects/from-url",
            json={"url": "https://www.youtube.com/watch?v=yt4k123", "trim_start": 100.0, "trim_end": 90.0},
        )
        assert bad_trim.status_code == 400
    finally:
        app.dependency_overrides.clear()
