"""Local-first direct social media upload & ready-to-post package helpers.

Supports:
1. Packaging rendered clips + SRT subtitles + copy-paste captions/hashtags into
   a clean ZIP archive for instant manual sharing (zero credentials required).
2. Direct uploading to **YouTube Data API v3** (Shorts resumable upload),
   **TikTok Content Posting API**, or **Instagram Graph API (Reels)** using
   user-supplied OAuth access tokens stored locally in SQLite preferences.
"""

from __future__ import annotations

import json
import math
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from viralcut.core.logging import get_logger

__all__ = [
    "SOCIAL_PLATFORMS",
    "UploadOutcome",
    "create_social_export_zip",
    "upload_to_social_platform",
]

_logger = get_logger("publishing.social")

SOCIAL_PLATFORMS: dict[str, dict[str, Any]] = {
    "youtube_shorts": {
        "name": "YouTube Shorts",
        "api_docs": "YouTube Data API v3 (10,000 free quota/day)",
        "required_fields": ["access_token"],
    },
    "tiktok": {
        "name": "TikTok",
        "api_docs": "TikTok Content Posting API v2 (free developer tier)",
        "required_fields": ["access_token"],
    },
    "instagram_reels": {
        "name": "Instagram Reels",
        "api_docs": "Instagram Graph API (requires public video URL + ig_user_id + access_token)",
        "required_fields": ["access_token", "ig_user_id"],
    },
}


@dataclass(frozen=True)
class UploadOutcome:
    """Result of a social upload attempt."""

    success: bool
    platform: str
    status: str  # "published" | "draft" | "failed"
    remote_id: str | None = None
    remote_url: str | None = None
    error: str | None = None


def create_social_export_zip(
    *,
    zip_path: Path,
    project_name: str,
    output_paths: list[str],
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Create a ZIP containing rendered MP4s, matching SRT captions, and post metadata."""
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_path.with_suffix(".zip.tmp")

    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, raw_mp4 in enumerate(output_paths):
            mp4 = Path(raw_mp4)
            if mp4.is_file():
                zf.write(mp4, arcname=mp4.name)
                # Include sibling SRT/ASS from captions/ subdir (by clip stem first, then index)
                captions_dir = mp4.parent / "captions"
                stem = f"clip_{idx + 1:02d}"
                for ext in (".srt", ".ass"):
                    candidates_sub = [
                        captions_dir / f"{mp4.stem}{ext}",
                        captions_dir / f"{stem}{ext}",
                        mp4.with_suffix(ext),
                    ]
                    if captions_dir.is_dir():
                        # Fallback match by stem prefix if rendered file includes variant suffix
                        for entry in sorted(captions_dir.glob(f"*{ext}")):
                            if entry.stem in mp4.stem or mp4.stem.startswith(entry.stem):
                                candidates_sub.insert(1, entry)
                                break
                    sub_file = next((p for p in candidates_sub if p.is_file()), None)
                    if sub_file is not None:
                        zf.write(sub_file, arcname=f"captions/{mp4.stem}{ext}")

        manifest = {
            "project_name": project_name,
            "clip_count": len(output_paths),
            "files": [Path(p).name for p in output_paths],
            "metadata": metadata or {},
        }
        zf.writestr("post_pack.json", json.dumps(manifest, indent=2))

    tmp_zip.replace(zip_path)
    return zip_path


def _iter_file_chunks(path: Path, start: int, end: int, chunk_size: int = 4 * 1024 * 1024) -> Iterator[bytes]:
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = end - start
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def upload_to_social_platform(
    *,
    platform: str,
    video_path: Path,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    privacy_status: str = "private",
    credentials: dict[str, str] | None = None,
    public_video_url: str | None = None,
) -> UploadOutcome:
    """Upload ``video_path`` to YouTube Shorts, TikTok, or Instagram Reels using user OAuth tokens."""
    if not video_path.is_file():
        return UploadOutcome(
            success=False,
            platform=platform,
            status="failed",
            error=f"Rendered clip file not found: {video_path}",
        )

    creds = credentials or {}
    token = (creds.get("access_token") or "").strip()
    if not token:
        return UploadOutcome(
            success=False,
            platform=platform,
            status="failed",
            error=(
                f"No OAuth access_token configured for {platform}. "
                "Add your free developer OAuth token in Publish Settings, or download the ZIP bundle."
            ),
        )

    import httpx

    clean_tags = [t.lstrip("#") for t in (tags or []) if t.strip()]
    plat = platform.lower()

    if plat in ("youtube", "youtube_shorts"):
        # YouTube Data API v3 resumable upload
        full_title = title.strip()[:100] or "Short"
        if "#shorts" not in full_title.lower() and "#shorts" not in description.lower():
            full_desc = f"{description.strip()}\n\n#Shorts".strip()
        else:
            full_desc = description.strip()

        snippet = {
            "snippet": {
                "title": full_title,
                "description": full_desc,
                "tags": clean_tags[:15],
                "categoryId": "22",
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }
        try:
            file_size = video_path.stat().st_size
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(file_size),
                "X-Upload-Content-Type": "video/mp4",
            }
            with httpx.Client(timeout=60.0) as client:
                init_resp = client.post(
                    "https://www.googleapis.com/upload/youtube/v3/videos"
                    "?uploadType=resumable&part=snippet,status",
                    headers=headers,
                    json=snippet,
                )
                init_resp.raise_for_status()
                upload_url = init_resp.headers.get("Location")
                if not upload_url:
                    return UploadOutcome(
                        success=False,
                        platform=platform,
                        status="failed",
                        error="YouTube API did not return a resumable upload URL.",
                    )
                up_resp = client.put(
                    upload_url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "video/mp4",
                        "Content-Length": str(file_size),
                    },
                    content=_iter_file_chunks(video_path, 0, file_size),
                )
                up_resp.raise_for_status()
                data = up_resp.json()
            vid_id = data.get("id")
            return UploadOutcome(
                success=True,
                platform=platform,
                status="published",
                remote_id=vid_id,
                remote_url=f"https://youtube.com/shorts/{vid_id}" if vid_id else None,
            )
        except Exception as exc:
            _logger.warning("YouTube Shorts upload failed: %s", exc)
            return UploadOutcome(success=False, platform=platform, status="failed", error=str(exc))

    if plat == "tiktok":
        # TikTok Content Posting API v2 (FILE_UPLOAD init -> chunked PUT)
        try:
            file_size = video_path.stat().st_size
            chunk_size = min(file_size, 10 * 1024 * 1024) if file_size > 0 else 0
            total_chunks = max(1, math.ceil(file_size / chunk_size)) if chunk_size > 0 else 1
            init_payload = {
                "post_info": {
                    "title": f"{title} {' '.join('#' + t for t in clean_tags[:5])}".strip()[:150],
                    "privacy_level": "SELF_ONLY" if privacy_status == "private" else "PUBLIC_TO_EVERYONE",
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": file_size,
                    "chunk_size": chunk_size,
                    "total_chunk_count": total_chunks,
                },
            }
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(
                    "https://open.tiktokapis.com/v2/post/publish/video/init/",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json; charset=UTF-8",
                    },
                    json=init_payload,
                )
                resp.raise_for_status()
                pdata = resp.json().get("data", {})
                up_url = pdata.get("upload_url")
                pub_id = pdata.get("publish_id")
                if not up_url:
                    return UploadOutcome(
                        success=False,
                        platform=platform,
                        status="failed",
                        error=f"TikTok init did not return upload_url: {resp.text}",
                    )
                for chunk_idx in range(total_chunks):
                    c_start = chunk_idx * chunk_size
                    c_end = min(file_size, c_start + chunk_size) if chunk_size > 0 else 0
                    c_len = max(0, c_end - c_start)
                    put_resp = client.put(
                        up_url,
                        headers={
                            "Content-Range": f"bytes {c_start}-{max(0, c_end - 1)}/{file_size}",
                            "Content-Length": str(c_len),
                            "Content-Type": "video/mp4",
                        },
                        content=_iter_file_chunks(video_path, c_start, c_end),
                    )
                    put_resp.raise_for_status()
            return UploadOutcome(
                success=True,
                platform=platform,
                status="published",
                remote_id=pub_id,
            )
        except Exception as exc:
            _logger.warning("TikTok upload failed: %s", exc)
            return UploadOutcome(success=False, platform=platform, status="failed", error=str(exc))

    if plat in ("instagram", "instagram_reels"):
        ig_user_id = (creds.get("ig_user_id") or "").strip()
        if not ig_user_id:
            return UploadOutcome(
                success=False,
                platform=platform,
                status="failed",
                error="Instagram Graph API requires 'ig_user_id' in addition to access_token.",
            )
        if not public_video_url:
            return UploadOutcome(
                success=False,
                platform=platform,
                status="failed",
                error="Instagram Reels Graph API requires a publicly reachable 'public_video_url' for container creation.",
            )
        try:
            with httpx.Client(timeout=45.0) as client:
                c_resp = client.post(
                    f"https://graph.facebook.com/v19.0/{ig_user_id}/media",
                    data={
                        "media_type": "REELS",
                        "video_url": public_video_url,
                        "caption": f"{title}\n\n{description}\n{' '.join('#' + t for t in clean_tags)}".strip(),
                        "access_token": token,
                    },
                )
                c_resp.raise_for_status()
                creation_id = c_resp.json().get("id")
                if not creation_id:
                    return UploadOutcome(
                        success=False,
                        platform=platform,
                        status="failed",
                        error="Instagram container creation did not return an id.",
                    )
                for _attempt in range(30):
                    st_resp = client.get(
                        f"https://graph.facebook.com/v19.0/{creation_id}",
                        params={"fields": "status_code,status", "access_token": token},
                    )
                    st_resp.raise_for_status()
                    st_data = st_resp.json()
                    status_code = str(st_data.get("status_code") or "").upper()
                    if status_code == "FINISHED":
                        break
                    if status_code in {"ERROR", "EXPIRED"}:
                        return UploadOutcome(
                            success=False,
                            platform=platform,
                            status="failed",
                            error=f"Instagram container failed ({status_code}): {st_data.get('status') or ''}".strip(),
                        )
                    time.sleep(2.0)
                else:
                    return UploadOutcome(
                        success=False,
                        platform=platform,
                        status="failed",
                        error="Timed out waiting for Instagram video container processing to finish.",
                    )
                p_resp = client.post(
                    f"https://graph.facebook.com/v19.0/{ig_user_id}/media_publish",
                    data={"creation_id": creation_id, "access_token": token},
                )
                p_resp.raise_for_status()
                media_id = p_resp.json().get("id")
            return UploadOutcome(
                success=True,
                platform=platform,
                status="published",
                remote_id=media_id,
            )
        except Exception as exc:
            _logger.warning("Instagram Reels upload failed: %s", exc)
            return UploadOutcome(success=False, platform=platform, status="failed", error=str(exc))

    return UploadOutcome(
        success=False,
        platform=platform,
        status="failed",
        error=f"Unsupported upload platform '{platform}'.",
    )
