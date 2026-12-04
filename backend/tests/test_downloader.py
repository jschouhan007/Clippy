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
    build_ydl_ssl_opts,
    download_video,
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
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"},
    )
    assert login_res.status_code == 200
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
