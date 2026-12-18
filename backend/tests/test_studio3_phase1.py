"""Phase 1 tests for Studio 3: URL validation, chapter adapters, manual upload, API & UI routes."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from viralcut.api.app import create_app
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.studio3.fetcher import (
    FetchError,
    GenericChapterAdapter,
    MangakAdapter,
    ingest_manual_files,
    validate_chapter_url,
)
from viralcut.studio3.schemas import Studio3Job
from viralcut.studio3.storage import create_studio3_job, load_studio3_job


def _make_png_bytes(width: int, height: int, color: tuple[int, int, int] = (20, 40, 80)) -> bytes:
    """Create a valid non-trivial PNG buffer larger than the 2KB minimum filter."""
    im = Image.new("RGB", (width, height), color)
    # Draw stripes so compressed size easily clears 2 KB
    px = im.load()
    assert px is not None
    for y in range(0, height, 3):
        for x in range(0, width, 2):
            px[x, y] = ((x * 7) % 255, (y * 11) % 255, ((x + y) * 5) % 255)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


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


def test_validate_chapter_url_ssrf_and_scheme_guards() -> None:
    assert validate_chapter_url("https://mangak.io/titles/abc/ch-1") == "https://mangak.io/titles/abc/ch-1"
    for bad in (
        "",
        "ftp://example.com/ch1",
        "file:///etc/passwd",
        "http://localhost:8000/ch1",
        "http://127.0.0.1/ch1",
        "http://192.168.1.10/ch1",
    ):
        with pytest.raises(FetchError):
            validate_chapter_url(bad)


def test_adapters_preserve_order_and_filter_noise() -> None:
    html = """
    <html>
      <head><title>Chapter 1 - The Former Pastor</title></head>
      <body>
        <header><img src="https://cdn.example.com/site-logo.png" /></header>
        <main class="reader-area">
          <img data-src="https://cdn.example.com/ch1/001.jpg" width="800" height="1200" />
          <img src="https://cdn.example.com/ads/promo-banner.jpg" />
          <img srcset="https://cdn.example.com/ch1/002-low.jpg 400w, https://cdn.example.com/ch1/002-hd.jpg 1200w" />
          <img data-original="/ch1/003.webp" alt="page 3" />
          <img src="/assets/discord-badge.png" />
          <img src="/assets/tiny.jpg" width="80" height="80" />
        </main>
        <footer><img src="/credits/join-us.png" /></footer>
      </body>
    </html>
    """
    url = "https://mangak.io/titles/pastor/chapter-1"
    adapter = MangakAdapter()
    assert adapter.matches(url) is True

    extracted = adapter.extract_from_html(url, html, status_code=200)
    assert extracted.blocked_reason is None
    assert extracted.chapter_label == "Chapter 1"
    assert [c.url for c in extracted.candidates] == [
        "https://cdn.example.com/ch1/001.jpg",
        "https://cdn.example.com/ch1/002-hd.jpg",
        "https://mangak.io/ch1/003.webp",
    ]
    assert extracted.filtered_noise_count >= 2


def test_mangak_next_data_adapter_extracts_full_chapter_and_metadata() -> None:
    html = """
    <html>
      <head><title>Mangak</title></head>
      <body>
        <img src="https://rx.rzyn.net/stickers/pepe/3.webp" class="sticker" />
        <script id="__NEXT_DATA__" type="application/json">
        {
          "props": {
            "pageProps": {
              "initialManga": {
                "name": "The Former Pastor's Otherworldly Life",
                "authors": [{"name": "MammothXM"}]
              },
              "initialChapter": {
                "name": "Chapter 1",
                "number": 1,
                "pages": [
                  {"url": "https://rx.qvzrc.org/r/p/1.webp", "width": 1400, "height": 936},
                  {"url": "https://rx.qvzrd.org/r/p/2.webp", "width": 900, "height": 1778},
                  {"url": "https://rx.qvzre.org/r/p/3.webp", "width": 900, "height": 1778}
                ]
              }
            }
          }
        }
        </script>
      </body>
    </html>
    """
    adapter = MangakAdapter()
    extracted = adapter.extract_from_html(
        "https://mangak.io/titles/abc/81eQ95P8-chapter-1",
        html,
        status_code=200,
    )
    assert extracted.title == "The Former Pastor's Otherworldly Life · Chapter 1"
    assert extracted.chapter_label == "Chapter 1"
    assert extracted.creator == "MammothXM"
    assert [c.url for c in extracted.candidates] == [
        "https://rx.qvzrc.org/r/p/1.webp",
        "https://rx.qvzrd.org/r/p/2.webp",
        "https://rx.qvzre.org/r/p/3.webp",
    ]


def test_adapter_detects_cloudflare_and_paywall_without_bypass() -> None:
    generic = GenericChapterAdapter()
    cf_res = generic.extract_from_html(
        "https://example.com/ch1",
        "<html><body><title>Just a moment...</title><div id='cf-browser-verification'>Checking your browser before accessing</div></body></html>",
        status_code=403,
    )
    assert cf_res.blocked_reason is not None
    assert "Cloudflare" in cf_res.blocked_reason or "403" in cf_res.blocked_reason

    login_res = generic.extract_from_html(
        "https://example.com/ch1",
        "<html><body><p>Sign in to read this chapter</p></body></html>",
        status_code=200,
    )
    assert login_res.blocked_reason is not None


def test_manual_upload_natural_sort_zip_and_dedupe(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path)
    job = create_studio3_job(Studio3Job(job_id="s3_test_zip1", name="Untitled Chapter"), cfg)

    p1 = _make_png_bytes(600, 900, (10, 20, 30))
    p2 = _make_png_bytes(600, 1400, (90, 20, 30))
    p10 = _make_png_bytes(600, 900, (20, 110, 40))
    tiny = _make_png_bytes(60, 60, (255, 0, 0))

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("page_10.png", p10)
        zf.writestr("page_2.png", p2)
        zf.writestr("page_1.png", p1)
        zf.writestr("page_1_copy.png", p1)  # exact duplicate
        zf.writestr("tiny_icon.png", tiny)  # too small
        zf.writestr("../escape.png", p1)  # path traversal must be ignored

    updated = ingest_manual_files(
        job.job_id,
        [("chapter_01.zip", zip_buf.getvalue())],
        settings=cfg,
    )
    assert updated.status == "done"
    assert len(updated.panels) == 3
    # Natural order: page_1 (900h), page_2 (1400h -> is_tall), page_10 (900h)
    assert updated.panels[0].height == 900
    assert updated.panels[1].height == 1400
    assert updated.panels[1].is_tall is True
    assert updated.fetch_stats is not None
    assert updated.fetch_stats.filtered_duplicates == 1
    assert updated.fetch_stats.filtered_ads_or_small >= 1


def test_studio3_api_lifecycle_upload_reorder_and_serve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _test_settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", str(cfg.database_url))
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    reset_settings_cache()

    app = create_app()
    with TestClient(app) as client:
        r_cfg = client.get("/api/v1/studio3/config")
        assert r_cfg.status_code == 200
        cfg_json = r_cfg.json()
        assert len(cfg_json["presets"]) == 7
        assert len(cfg_json["voices"]) == 6

        # Invalid URL blocked immediately
        r_bad = client.post("/api/v1/studio3/jobs", json={"source_url": "http://127.0.0.1:9999/ch1"})
        assert r_bad.status_code == 400

        # Create manual job
        r_create = client.post("/api/v1/studio3/jobs", json={"name": "Pastor Ch 1", "start_fetch": False})
        assert r_create.status_code == 201
        job_id = r_create.json()["job_id"]

        # Upload two valid panels
        img_a = _make_png_bytes(640, 960, (15, 60, 120))
        img_b = _make_png_bytes(640, 1020, (120, 40, 20))
        r_up = client.post(
            f"/api/v1/studio3/jobs/{job_id}/upload",
            files=[
                ("files", ("02.png", img_b, "image/png")),
                ("files", ("01.png", img_a, "image/png")),
            ],
            data={"replace": "true"},
        )
        assert r_up.status_code == 200
        up_json = r_up.json()
        assert len(up_json["panels"]) == 2
        assert up_json["panels"][0]["height"] == 960
        assert up_json["panels"][1]["height"] == 1020

        pid0 = up_json["panels"][0]["id"]
        pid1 = up_json["panels"][1]["id"]

        # Reorder + mark hero + exclude one + save attribution
        r_patch = client.patch(
            f"/api/v1/studio3/jobs/{job_id}/panels",
            json={
                "ordered_ids": [pid1, pid0],
                "updates": [{"id": pid1, "is_hero": True}, {"id": pid0, "kept": False}],
                "source_attribution": {
                    "title": "Former Pastor",
                    "chapter": "Chapter 1",
                    "link": "https://example.com/ch1",
                    "creator": "Artist",
                },
            },
        )
        assert r_patch.status_code == 200
        patched = r_patch.json()
        assert [p["id"] for p in patched["panels"]] == [pid1, pid0]
        assert patched["panels"][0]["is_hero"] is True
        assert patched["panels"][1]["kept"] is False

        # Serve image endpoint (full + cached thumbnail)
        r_img = client.get(f"/api/v1/studio3/jobs/{job_id}/panels/{pid1}/image")
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/")
        r_thumb = client.get(f"/api/v1/studio3/jobs/{job_id}/panels/{pid1}/image?w=220")
        assert r_thumb.status_code == 200
        assert len(r_thumb.content) < len(r_img.content)

        # Delete job
        r_del = client.delete(f"/api/v1/studio3/jobs/{job_id}")
        assert r_del.status_code == 204
        assert load_studio3_job(job_id, cfg) is None

    reset_settings_cache()
