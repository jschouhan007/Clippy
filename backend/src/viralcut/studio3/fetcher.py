"""Studio 3 Chapter Fetcher & Manual Upload Ingestor.

Implements Section 3 of the Studio 3 spec:
- Strict http/https + non-private-IP SSRF guard.
- Site-adapter architecture (`MangakAdapter` + `GenericChapterAdapter`).
- Static HTML extraction first (`BeautifulSoup` + JSON hydration fallback),
  then headless Playwright scroll/lazy-load fallback for JS-rendered pages.
- Strict anti-bot / Cloudflare / CAPTCHA / login / DRM detection: never bypasses;
  raises ``FetchBlockedError`` with clear guidance to use manual upload or try
  another chapter URL.
- Rate-limited, backoff-retried image downloading with disk caching, reading-order
  preservation, ad/logo/avatar/banner/credit filtering, and SHA-256 deduplication.
- Manual upload fallback for images, folders (multi-file), ZIP archives, and PDFs.
"""

from __future__ import annotations

import io
import ipaddress
import json
import re
import socket
import time
import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from viralcut.core.config import Settings, get_settings
from viralcut.core.hashing import hash_bytes, short_hash
from viralcut.core.logging import get_logger
from viralcut.studio3.schemas import FetchStats, PanelRecord, SourceAttribution, Studio3Job
from viralcut.studio3.storage import (
    get_studio3_download_cache_dir,
    get_studio3_job_dirs,
    is_studio3_cancelled,
    load_studio3_job,
    save_studio3_job,
    update_studio3_job_status,
)

__all__ = [
    "FetchBlockedError",
    "FetchCancelledError",
    "FetchError",
    "GenericChapterAdapter",
    "MangakAdapter",
    "fetch_chapter_url",
    "ingest_manual_files",
    "register_adapter",
    "validate_chapter_url",
]

_logger = get_logger("studio3.fetcher")

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".avif"}
_SKIP_EXTS = {".svg", ".ico", ".gif"}
_NATURAL_SORT_RE = re.compile(r"(\d+)")

# Keywords strongly correlated with site chrome, ads, avatars, credits, and UI icons.
_NOISE_URL_KEYWORDS = (
    "logo",
    "favicon",
    "avatar",
    "profile",
    "banner",
    "advert",
    "/ads/",
    "ad-",
    "doubleclick",
    "googlesyndication",
    "sponsor",
    "patreon",
    "ko-fi",
    "kofi",
    "paypal",
    "discord",
    "recruit",
    "join-us",
    "credits",
    "credit-page",
    "watermark",
    "badge",
    "emoji",
    "sticker",
    "/stickers/",
    "klipy.com",
    "giphy.com",
    "tenor.com",
    "spinner",
    "loading",
    "placeholder",
    "/thumb",
    "thumbnail",
    "/cover",
    "cover-",
)

_CREDIT_CLASS_HINTS = ("logo", "avatar", "banner", "header", "footer", "sidebar", "nav", "ad-", "promo", "sticker", "gif-embed", "cmt-emoji")

_BLOCK_HTML_MARKERS = (
    "cf-browser-verification",
    "challenges.cloudflare.com",
    "cdn-cgi/challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "g-recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "checking your browser before accessing",
    "ddos-guard",
)

_LOGIN_HTML_MARKERS = (
    "sign in to read",
    "log in to read",
    "login required",
    "members only",
    "subscribe to unlock",
    "purchase coins",
    "buy chapter",
)

_MAX_IMAGE_BYTES = 25 * 1024 * 1024
_MAX_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
_MAX_PANELS_PER_CHAPTER = 400


class FetchError(RuntimeError):
    """Readable fetch failure."""


class FetchBlockedError(FetchError):
    """Raised when a target site requires login/paywall or uses anti-bot/CAPTCHA."""


class FetchCancelledError(FetchError):
    """Raised when user cancels an active fetch job."""


def _natural_key(name: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in _NATURAL_SORT_RE.split(name)]


def validate_chapter_url(raw_url: str) -> str:
    """Validate URL scheme (http/https) and block private/loopback SSRF targets."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise FetchError("Chapter URL is empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise FetchError("Only valid http:// or https:// chapter URLs are allowed.")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise FetchError("Local/private network URLs are not permitted for chapter fetching.")

    # Reject literal private/loopback IPv4/IPv6
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise FetchError("Private or loopback IP targets are not permitted.")
    except ValueError:
        pass

    # Check DNS resolution if available offline/online without failing strictly on DNS errors
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        for info in infos:
            addr = info[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(addr)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                raise FetchError("Target hostname resolves to a private or loopback IP address.")
    except socket.gaierror:
        # Let httpx/Playwright produce the readable network error if offline
        pass
    return cleaned


@dataclass(frozen=True)
class ExtractedCandidate:
    url: str
    alt: str = ""
    width_hint: int | None = None
    height_hint: int | None = None


@dataclass
class ExtractedChapter:
    title: str
    chapter_label: str
    creator: str
    candidates: list[ExtractedCandidate]
    filtered_noise_count: int = 0
    blocked_reason: str | None = None


def _pick_best_from_srcset(srcset: str, base_url: str) -> str | None:
    best_url: str | None = None
    best_score = -1.0
    for item in (srcset or "").split(","):
        part = item.strip()
        if not part:
            continue
        tokens = part.split()
        raw_u = tokens[0]
        score = 1.0
        if len(tokens) >= 2:
            desc = tokens[1].lower()
            if desc.endswith("w") and desc[:-1].isdigit():
                score = float(desc[:-1])
            elif desc.endswith("x"):
                try:
                    score = float(desc[:-1]) * 1000.0
                except ValueError:
                    pass
        resolved = urljoin(base_url, raw_u)
        if score > best_score:
            best_score = score
            best_url = resolved
    return best_url


def _is_noise_url(url: str, alt: str = "") -> bool:
    low = url.lower()
    if low.startswith("data:image/svg") or low.startswith("data:image/gif"):
        return True
    parsed = urlparse(low)
    ext = Path(parsed.path).suffix
    if ext in _SKIP_EXTS:
        return True
    combined = f"{parsed.path} {parsed.query} {(alt or '').lower()}"
    return any(kw in combined for kw in _NOISE_URL_KEYWORDS)


def _detect_block_reason(status_code: int | None, html: str) -> str | None:
    low = (html or "").lower()
    for marker in _BLOCK_HTML_MARKERS:
        if marker in low:
            return (
                "Target site returned a Cloudflare / anti-bot / CAPTCHA challenge. "
                "ClipCat never bypasses protections — try another chapter URL or upload images/ZIP/PDF directly."
            )
    if status_code in {401, 403}:
        return (
            f"Target site denied access (HTTP {status_code}). "
            "It may require login or block automated fetches. Try another URL or upload images/ZIP/PDF directly."
        )
    if status_code == 429:
        return "Target site rate-limited requests (HTTP 429). Wait a minute, try another URL, or upload files manually."
    # Only treat login/paywall text as block when page has very few readable image tags
    if "<img" not in low or low.count("<img") < 3:
        for marker in _LOGIN_HTML_MARKERS:
            if marker in low:
                return (
                    "Target chapter appears gated behind a login or paywall. "
                    "ClipCat never bypasses paywalls — try a free source URL or upload files manually."
                )
    return None


def _extract_urls_from_json_blob(obj: Any, base_url: str, out: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if isinstance(v, str) and any(h in kl for h in ("img", "image", "page", "url", "src", "cdn")):
                if v.startswith(("http://", "https://", "//", "/")) and any(
                    ext in v.lower() for ext in (".jpg", ".jpeg", ".png", ".webp", ".avif")
                ):
                    out.append(urljoin(base_url, v))
            else:
                _extract_urls_from_json_blob(v, base_url, out)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, str) and item.startswith(("http://", "https://", "//", "/")) and any(
                ext in item.lower() for ext in (".jpg", ".jpeg", ".png", ".webp", ".avif")
            ):
                out.append(urljoin(base_url, item))
            elif isinstance(item, (dict, list)):
                _extract_urls_from_json_blob(item, base_url, out)


class SiteAdapter(ABC):
    """Base adapter for parsing chapter HTML / rendered DOM into ordered image candidates."""

    name: str = "generic"

    @abstractmethod
    def matches(self, url: str) -> bool:
        ...

    @abstractmethod
    def extract_from_html(self, url: str, html: str, *, status_code: int | None = None) -> ExtractedChapter:
        ...


class GenericChapterAdapter(SiteAdapter):
    """Generic manhwa/webtoon reader extractor handling lazy attrs, srcset, and hydration JSON."""

    name = "generic"
    _CONTAINER_SELECTORS = (
        "main",
        "#readerarea",
        ".reading-content",
        ".chapter-content",
        ".container-chapter-reader",
        "[class*='reader']",
        "[class*='chapter']",
        "[id*='chapter']",
        "article",
    )

    def matches(self, url: str) -> bool:
        return True

    def _extract_title_and_chapter(self, soup: BeautifulSoup, url: str) -> tuple[str, str]:
        h1 = soup.find("h1")
        raw_title = (
            h1.get_text(" ", strip=True)
            if h1 and h1.get_text(strip=True)
            else (soup.title.get_text(" ", strip=True) if soup.title else "")
        )
        raw_title = re.sub(r"\s+", " ", raw_title).strip()
        chap_match = re.search(r"(?:chapter|ch\.?|ep\.?|episode)\s*[-:#]?\s*(\d+(?:\.\d+)?)", raw_title or url, re.I)
        chap_label = f"Chapter {chap_match.group(1)}" if chap_match else ""
        if not raw_title:
            slug = Path(urlparse(url).path).name or urlparse(url).netloc
            raw_title = slug.replace("-", " ").strip().title() or "Manhwa Chapter"
        return raw_title[:160], chap_label[:48]

    def _select_scope(self, soup: BeautifulSoup) -> list[Any]:
        for sel in self._CONTAINER_SELECTORS:
            nodes = soup.select(sel)
            img_total = sum(len(n.find_all("img")) for n in nodes)
            if img_total >= 3:
                return nodes
        return [soup]

    def extract_from_html(self, url: str, html: str, *, status_code: int | None = None) -> ExtractedChapter:
        blocked = _detect_block_reason(status_code, html)
        if blocked:
            return ExtractedChapter(title="Blocked Chapter", chapter_label="", creator="", candidates=[], blocked_reason=blocked)

        soup = BeautifulSoup(html, "lxml" if _has_lxml() else "html.parser")
        title, chap_label = self._extract_title_and_chapter(soup, url)

        candidates: list[ExtractedCandidate] = []
        seen_urls: set[str] = set()
        filtered = 0

        scopes = self._select_scope(soup)
        for scope in scopes:
            for img in scope.find_all("img"):
                # Check ancestor chrome tags
                parent_classes = " ".join(
                    " ".join(p.get("class") or []) + " " + (p.get("id") or "")
                    for p in list(img.parents)[:3]
                ).lower()
                if any(h in parent_classes for h in _CREDIT_CLASS_HINTS):
                    filtered += 1
                    continue

                raw_src = None
                # Prefer high-res srcset or explicit lazy-loading attributes over placeholder src
                if img.get("srcset") or img.get("data-srcset"):
                    raw_src = _pick_best_from_srcset(str(img.get("data-srcset") or img.get("srcset")), url)
                if not raw_src:
                    for attr in ("data-src", "data-original", "data-lazy-src", "data-url", "data-echo", "data-cfsrc", "src"):
                        val = img.get(attr)
                        if isinstance(val, str) and val.strip() and not val.strip().startswith("data:image/svg"):
                            raw_src = urljoin(url, val.strip())
                            break
                if not raw_src:
                    continue

                alt = str(img.get("alt") or "").strip()
                if _is_noise_url(raw_src, alt):
                    filtered += 1
                    continue

                # Respect explicit tiny HTML dimensions when present
                w_hint = _parse_int_attr(img.get("width"))
                h_hint = _parse_int_attr(img.get("height"))
                if (w_hint is not None and w_hint < 200) or (h_hint is not None and h_hint < 150):
                    filtered += 1
                    continue

                if raw_src in seen_urls:
                    continue
                seen_urls.add(raw_src)
                candidates.append(ExtractedCandidate(url=raw_src, alt=alt, width_hint=w_hint, height_hint=h_hint))

        # JSON hydration fallback (e.g. Next.js __NEXT_DATA__ or inline chapter JSON scripts)
        if len(candidates) < 6:
            json_urls: list[str] = []
            for script in soup.find_all("script"):
                txt = (script.string or "").strip()
                if not txt:
                    continue
                if script.get("id") == "__NEXT_DATA__" or txt.startswith("{"):
                    try:
                        parsed_json = json.loads(txt)
                        _extract_urls_from_json_blob(parsed_json, url, json_urls)
                    except Exception:
                        pass
                # Also catch inline JS arrays of image URLs inside hydration payloads
                for m in re.findall(r'https?://[^\s"\'<>\\]+\.(?:jpg|jpeg|png|webp|avif)(?:\?[^\s"\'<>\\]*)?', txt, re.I):
                    json_urls.append(m)
            for ju in json_urls:
                if _is_noise_url(ju):
                    filtered += 1
                    continue
                if ju not in seen_urls:
                    seen_urls.add(ju)
                    candidates.append(ExtractedCandidate(url=ju))

        return ExtractedChapter(
            title=title,
            chapter_label=chap_label,
            creator="",
            candidates=candidates[:_MAX_PANELS_PER_CHAPTER],
            filtered_noise_count=filtered,
        )


class MangakAdapter(GenericChapterAdapter):
    """Site adapter tailored for mangak.io (__NEXT_DATA__ full chapter pages + DOM fallback)."""

    name = "mangak.io"
    _CONTAINER_SELECTORS = (
        "[class*='chapter-image']",
        "[class*='reader']",
        "[class*='pages']",
        "main",
        "article",
    )

    def matches(self, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return host == "mangak.io" or host.endswith(".mangak.io")

    def extract_from_html(self, url: str, html: str, *, status_code: int | None = None) -> ExtractedChapter:
        blocked = _detect_block_reason(status_code, html)
        if blocked:
            return ExtractedChapter(title="Blocked Chapter", chapter_label="", creator="", candidates=[], blocked_reason=blocked)

        soup = BeautifulSoup(html, "lxml" if _has_lxml() else "html.parser")
        nd = soup.find("script", id="__NEXT_DATA__")
        if nd and nd.string:
            try:
                payload = json.loads(nd.string)
                page_props = payload.get("props", {}).get("pageProps", {})
                ic = page_props.get("initialChapter") or {}
                im = page_props.get("initialManga") or {}
                raw_pages = ic.get("pages") or []
                raw_images = ic.get("images") or []

                candidates: list[ExtractedCandidate] = []
                seen: set[str] = set()
                if isinstance(raw_pages, list) and raw_pages:
                    for item in raw_pages:
                        if isinstance(item, dict) and item.get("url"):
                            u = urljoin(url, str(item["url"]).strip())
                            if u not in seen and not _is_noise_url(u):
                                seen.add(u)
                                candidates.append(
                                    ExtractedCandidate(
                                        url=u,
                                        width_hint=_parse_int_attr(item.get("width")),
                                        height_hint=_parse_int_attr(item.get("height")),
                                    )
                                )
                elif isinstance(raw_images, list) and raw_images:
                    for u_raw in raw_images:
                        if isinstance(u_raw, str) and u_raw.strip():
                            u = urljoin(url, u_raw.strip())
                            if u not in seen and not _is_noise_url(u):
                                seen.add(u)
                                candidates.append(ExtractedCandidate(url=u))

                if candidates:
                    manga_title = str(im.get("name") or im.get("title") or "").strip()
                    chap_name = str(ic.get("name") or "").strip()
                    chap_num = ic.get("number")
                    chap_label = chap_name or (f"Chapter {chap_num}" if chap_num is not None else "")
                    authors = [
                        str(a.get("name") or "").strip()
                        for a in (im.get("authors") or [])
                        if isinstance(a, dict) and a.get("name")
                    ]
                    artists = [
                        str(a.get("name") or "").strip()
                        for a in (im.get("artists") or [])
                        if isinstance(a, dict) and a.get("name")
                    ]
                    creators = ", ".join(dict.fromkeys([*authors, *artists]))[:140]
                    full_title = (
                        f"{manga_title} · {chap_label}" if manga_title and chap_label else (manga_title or chap_label or "Mangak Chapter")
                    )[:160]
                    return ExtractedChapter(
                        title=full_title,
                        chapter_label=chap_label[:48],
                        creator=creators,
                        candidates=candidates[:_MAX_PANELS_PER_CHAPTER],
                        filtered_noise_count=0,
                    )
            except Exception:
                pass

        return super().extract_from_html(url, html, status_code=status_code)


_ADAPTERS: list[SiteAdapter] = [
    MangakAdapter(),
    GenericChapterAdapter(),
]


def register_adapter(adapter: SiteAdapter) -> None:
    """Register an optional site adapter ahead of the generic fallback."""
    _ADAPTERS.insert(0, adapter)


def _select_adapter(url: str) -> SiteAdapter:
    for adapter in _ADAPTERS:
        if adapter.matches(url):
            return adapter
    return GenericChapterAdapter()


def _has_lxml() -> bool:
    import importlib.util

    return importlib.util.find_spec("lxml") is not None


def _parse_int_attr(val: Any) -> int | None:
    if val is None:
        return None
    try:
        s = re.sub(r"[^\d]", "", str(val))
        return int(s) if s else None
    except Exception:
        return None


def _save_validated_panel_image(
    img_bytes: bytes,
    *,
    raw_dir: Path,
    panels_dir: Path,
    panel_idx: int,
    source_url: str | None,
    orig_ext_hint: str = ".jpg",
    seen_hashes: set[str],
) -> tuple[PanelRecord | None, str]:
    """Validate image bytes with Pillow, filter ads/banners/duplicates, save raw + panel."""
    if not img_bytes or len(img_bytes) < 2048:
        return None, "small"
    digest = hash_bytes(img_bytes)
    if digest in seen_hashes:
        return None, "duplicate"

    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            im_exif = ImageOps.exif_transpose(im)
            width, height = im_exif.size
            fmt = (im_exif.format or "").upper()
            # Filter tiny icons, avatars, UI buttons, and wide flat ad banners
            if width < 220 or height < 180:
                return None, "small"
            if width > 700 and height < 110:
                return None, "small"
            if fmt == "GIF" and width < 500:
                return None, "small"

            seen_hashes.add(digest)
            pid = f"p{panel_idx:03d}"
            raw_ext = orig_ext_hint if orig_ext_hint in _IMAGE_EXTS else (
                ".png" if fmt == "PNG" else (".webp" if fmt == "WEBP" else ".jpg")
            )
            raw_path = raw_dir / f"{pid}{raw_ext}"
            raw_path.write_bytes(img_bytes)

            # Save uniform RGB PNG/JPG inside panels/ for fast browser preview & Phase 2 CV/OCR
            rgb = im_exif.convert("RGB") if im_exif.mode not in ("RGB", "L") else im_exif
            if rgb.mode == "L":
                rgb = rgb.convert("RGB")
            panel_filename = f"{pid}.jpg"
            panel_path = panels_dir / panel_filename
            rgb.save(panel_path, format="JPEG", quality=93, optimize=True)

            return (
                PanelRecord(
                    id=pid,
                    order=panel_idx - 1,
                    filename=panel_filename,
                    raw_path=str(raw_path),
                    panel_path=str(panel_path),
                    source_url=source_url,
                    width=int(width),
                    height=int(height),
                    file_size_bytes=panel_path.stat().st_size,
                    sha256=digest,
                    kept=True,
                    is_hero=False,
                    is_tall=bool(height >= width * 2.2),
                    confidence=1.0,
                ),
                "ok",
            )
    except Exception:
        return None, "invalid"


def _fetch_html_static(url: str, *, timeout: float = 20.0) -> tuple[int, str, str]:
    import httpx

    headers = {
        "User-Agent": _BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": f"{urlparse(url).scheme}://{urlparse(url).netloc}/",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        if attempt > 0:
            time.sleep(0.8 * (2 ** (attempt - 1)))
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
                resp = client.get(url)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    continue
                return resp.status_code, str(resp.url), resp.text
        except Exception as exc:
            last_exc = exc
    raise FetchError(f"Could not reach chapter URL: {last_exc}")


def _fetch_html_playwright(
    url: str,
    adapter: SiteAdapter,
    *,
    scraper_profile: str = "auto",
) -> ExtractedChapter:
    """Headless Chromium fallback for lazy/JS-rendered chapters; never bypasses anti-bot."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise FetchError(
            "Static HTML had too few images and Playwright is not installed. Upload images/ZIP/PDF instead."
        ) from exc

    is_aggr = scraper_profile == "aggressive_scroll"
    is_cons = scraper_profile == "conservative"
    init_wait = 2000 if is_aggr else (1800 if is_cons else 1400)
    max_scrolls = 24 if is_aggr else (14 if is_cons else 12)
    step_wait = 480 if is_aggr else (720 if is_cons else 320)

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:
            raise FetchError(
                f"Headless browser not ready ({exc}). Run 'playwright install chromium' or upload images manually."
            ) from exc
        try:
            context = browser.new_context(
                user_agent=_BROWSER_UA,
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()
            resp = page.goto(url, wait_until="domcontentloaded", timeout=35000 if is_aggr else 30000)
            status_code = resp.status if resp else None
            page.wait_for_timeout(init_wait)
            initial_html = page.content()
            blocked = _detect_block_reason(status_code, initial_html)
            if blocked:
                return ExtractedChapter(
                    title="Blocked Chapter",
                    chapter_label="",
                    creator="",
                    candidates=[],
                    blocked_reason=blocked,
                )

            # Scroll gently to trigger lazy-loaded panels
            for _ in range(max_scrolls):
                page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.82))")
                page.wait_for_timeout(step_wait)
                at_bottom = page.evaluate(
                    "(window.innerHeight + window.scrollY) >= (document.body.scrollHeight - 40)"
                )
                if at_bottom:
                    break
            page.wait_for_timeout(1000 if is_aggr else 700)

            rendered_html = page.content()
            extracted = adapter.extract_from_html(str(page.url), rendered_html, status_code=status_code)

            # Check for canvas-only protected readers when zero normal images were found
            if not extracted.candidates and not extracted.blocked_reason:
                canvas_count = page.locator("canvas").count()
                if canvas_count >= 2:
                    extracted.blocked_reason = (
                        "This reader renders panels on DRM/scrambled <canvas> elements. "
                        "ClipCat does not bypass reader protections — try another URL or drop local images."
                    )
            return extracted
        finally:
            browser.close()


def _download_image_cached(
    url: str,
    *,
    referer: str,
    cache_dir: Path,
    client: Any = None,
    timeout: float = 20.0,
) -> tuple[bytes | None, bool]:
    """Download image bytes with disk caching & backoff; returns (bytes, from_cache)."""
    import httpx

    cache_key = short_hash(hash_bytes(url.encode("utf-8")), length=24)
    cache_file = cache_dir / f"{cache_key}.bin"
    if cache_file.is_file() and cache_file.stat().st_size > 2048:
        return cache_file.read_bytes(), True

    headers = {
        "User-Agent": _BROWSER_UA,
        "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
        "Referer": referer,
    }
    own_client = client is None
    active_client = client or httpx.Client(timeout=timeout, follow_redirects=True, headers=headers)
    try:
        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.5 * (2 ** (attempt - 1)))
            try:
                resp = active_client.get(url, headers=headers)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    continue
                if resp.status_code != 200:
                    return None, False
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and not (ctype.startswith("image/") or "octet-stream" in ctype):
                    return None, False
                data = resp.content
                if len(data) > _MAX_IMAGE_BYTES or len(data) < 2048:
                    return None, False
                try:
                    cache_file.write_bytes(data)
                except Exception:
                    pass
                return data, False
            except Exception:
                continue
        return None, False
    finally:
        if own_client:
            active_client.close()


def fetch_chapter_url(
    job_id: str,
    raw_url: str,
    *,
    scraper_profile: str = "auto",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Fetch a chapter URL into ``job_id`` while preserving reading order and caching raw images."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    cache_dir = get_studio3_download_cache_dir(cfg)

    try:
        url = validate_chapter_url(raw_url)
    except FetchError as exc:
        update_studio3_job_status(
            job_id,
            status="failed",
            progress=0.0,
            stage_message="Invalid URL",
            error=str(exc),
            settings=cfg,
        )
        raise

    adapter = _select_adapter(url)
    update_studio3_job_status(
        job_id,
        status="fetching",
        progress=0.08,
        stage_message=f"Connecting to {urlparse(url).netloc} ({adapter.name})...",
        clear_errors=True,
        settings=cfg,
    )

    try:
        if is_studio3_cancelled(job_id):
            raise FetchCancelledError("Cancelled by user.")

        status_code, final_url, html = _fetch_html_static(url)
        extracted = adapter.extract_from_html(final_url, html, status_code=status_code)
        strategy = "static"

        # Force headless browser pass when aggressive_scroll requested, or when static yielded < 2 images
        need_pw = (not extracted.blocked_reason) and (
            scraper_profile == "aggressive_scroll" or len(extracted.candidates) < 2
        )
        if need_pw:
            update_studio3_job_status(
                job_id,
                status="fetching",
                progress=0.20,
                stage_message="Loading lazy JS panels with headless browser...",
                settings=cfg,
            )
            pw_extracted = _fetch_html_playwright(
                final_url, adapter, scraper_profile=scraper_profile
            )
            if pw_extracted.blocked_reason or len(pw_extracted.candidates) >= len(extracted.candidates):
                extracted = pw_extracted
                strategy = "playwright"

        if extracted.blocked_reason:
            raise FetchBlockedError(extracted.blocked_reason)

        if not extracted.candidates:
            raise FetchError(
                "No readable chapter images were found on this page. "
                "Try another site URL or upload images / ZIP / PDF directly."
            )

        # Clean previous raw/panels before writing fresh chapter panels
        for d in (dirs.raw_dir, dirs.panels_dir):
            for item in d.iterdir():
                if item.is_file():
                    item.unlink(missing_ok=True)

        total = len(extracted.candidates)
        seen_hashes: set[str] = set()
        panels: list[PanelRecord] = []
        filtered_small = extracted.filtered_noise_count
        filtered_dupes = 0
        panel_num = 1
        cache_hits = 0

        from concurrent.futures import ThreadPoolExecutor, as_completed

        import httpx

        downloaded_slots: list[tuple[bytes | None, bool]] = [(None, False)] * total
        completed = 0
        dl_workers = 2 if scraper_profile == "conservative" else 4
        pool_limits = httpx.Limits(max_connections=dl_workers + 2, max_keepalive_connections=dl_workers)
        with httpx.Client(timeout=20.0, follow_redirects=True, limits=pool_limits) as shared_client:
            with ThreadPoolExecutor(max_workers=dl_workers) as pool:
                future_map = {
                    pool.submit(
                        _download_image_cached,
                        cand.url,
                        referer=final_url,
                        cache_dir=cache_dir,
                        client=shared_client,
                    ): idx
                    for idx, cand in enumerate(extracted.candidates)
                }
                for fut in as_completed(future_map):
                    if is_studio3_cancelled(job_id):
                        raise FetchCancelledError("Cancelled by user.")
                    slot_idx = future_map[fut]
                    try:
                        downloaded_slots[slot_idx] = fut.result()
                    except Exception:
                        downloaded_slots[slot_idx] = (None, False)
                    completed += 1
                    if completed == 1 or completed == total or completed % 8 == 0:
                        pct = 0.25 + (0.50 * completed / max(1, total))
                        update_studio3_job_status(
                            job_id,
                            status="fetching",
                            progress=pct,
                            stage_message=f"Downloading panels ({completed}/{total})...",
                            settings=cfg,
                        )

        update_studio3_job_status(
            job_id,
            status="processing",
            progress=0.80,
            stage_message=f"Validating & ordering {total} downloaded panels...",
            settings=cfg,
        )

        for idx, cand in enumerate(extracted.candidates):
            if is_studio3_cancelled(job_id):
                raise FetchCancelledError("Cancelled by user.")
            raw_bytes, from_cache = downloaded_slots[idx]
            if from_cache:
                cache_hits += 1
            if not raw_bytes:
                filtered_small += 1
                continue
            ext_hint = Path(urlparse(cand.url).path).suffix.lower()
            panel_rec, reason = _save_validated_panel_image(
                raw_bytes,
                raw_dir=dirs.raw_dir,
                panels_dir=dirs.panels_dir,
                panel_idx=panel_num,
                source_url=cand.url,
                orig_ext_hint=ext_hint,
                seen_hashes=seen_hashes,
            )
            if panel_rec is None:
                if reason == "duplicate":
                    filtered_dupes += 1
                else:
                    filtered_small += 1
                continue
            panels.append(panel_rec)
            panel_num += 1

        if not panels:
            raise FetchError(
                "Downloaded assets were all too small, ads, or unsupported formats. "
                "Try another chapter link or upload local images / ZIP / PDF."
            )

        job = load_studio3_job(job_id, cfg)
        if job is not None:
            job.source_url = url
            if job.name in ("Untitled Chapter", "", "Manhwa Chapter") or job.name.startswith("Chapter "):
                job.name = extracted.title
            job.source_attribution = SourceAttribution(
                title=extracted.title,
                chapter=extracted.chapter_label or job.source_attribution.chapter,
                link=url,
                creator=extracted.creator or job.source_attribution.creator,
            )
            job.panels = panels
            job.fetch_stats = FetchStats(
                strategy=strategy,
                adapter=adapter.name,
                candidates_found=total,
                filtered_ads_or_small=filtered_small,
                filtered_duplicates=filtered_dupes,
                kept_count=len(panels),
                from_cache=bool(cache_hits and cache_hits == len(panels)),
            )
            job.status = "done"
            job.progress = 1.0
            job.stage_message = f"Loaded {len(panels)} panels in reading order."
            job.error = None
            job.blocked_reason = None
            save_studio3_job(job, cfg)

        # Auto-slice mega vertical webtoon strips (e.g. 690x12800 from kingofshojo) immediately
        # so the user gets individual Shorts-proportioned panels instead of giant ribbons.
        if any((p.height / max(1, p.width)) >= 2.65 for p in panels):
            try:
                from viralcut.studio3.panels import process_and_slice_panels

                sliced = process_and_slice_panels(job_id, settings=cfg)
                kept_ct = sum(1 for p in sliced.panels if p.kept)
                return {
                    "kept": kept_ct,
                    "strategy": strategy,
                    "adapter": adapter.name,
                    "auto_sliced": True,
                }
            except Exception as slice_exc:
                _logger.warning("Auto-slice skipped after fetch for %s: %s", job_id, slice_exc)

        return {"kept": len(panels), "strategy": strategy, "adapter": adapter.name}

    except FetchCancelledError as exc:
        update_studio3_job_status(
            job_id,
            status="cancelled",
            stage_message="Fetch cancelled by user.",
            error=str(exc),
            settings=cfg,
        )
        raise
    except FetchBlockedError as exc:
        update_studio3_job_status(
            job_id,
            status="failed",
            progress=0.0,
            stage_message="Site blocked automated fetch",
            error=str(exc),
            blocked_reason=str(exc),
            settings=cfg,
        )
        raise
    except Exception as exc:
        update_studio3_job_status(
            job_id,
            status="failed",
            progress=0.0,
            stage_message="Chapter fetch failed",
            error=str(exc),
            settings=cfg,
        )
        raise


def _extract_images_from_zip(raw_zip: bytes) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist() if not info.is_dir())
        if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
            raise FetchError("ZIP archive uncompressed size exceeds 500 MB limit.")
        members = [
            info
            for info in zf.infolist()
            if not info.is_dir()
            and not Path(info.filename).name.startswith((".", "__MACOSX"))
            and ".." not in Path(info.filename).parts
            and Path(info.filename).suffix.lower() in _IMAGE_EXTS
        ]
        members.sort(key=lambda info: _natural_key(info.filename))
        for info in members[:_MAX_PANELS_PER_CHAPTER]:
            out.append((Path(info.filename).name, zf.read(info.filename)))
    return out


def _extract_images_from_pdf(raw_pdf: bytes) -> list[tuple[str, bytes]]:
    try:
        from pypdf import PdfReader
    except Exception as exc:
        raise FetchError("PDF fallback requires 'pypdf' to be installed in backend/.venv.") from exc

    reader = PdfReader(io.BytesIO(raw_pdf))
    out: list[tuple[str, bytes]] = []
    for p_idx, page in enumerate(reader.pages):
        try:
            images = getattr(page, "images", [])
            for i_idx, img_obj in enumerate(images):
                data = getattr(img_obj, "data", None)
                name = getattr(img_obj, "name", f"page_{p_idx + 1:03d}_{i_idx + 1:02d}.jpg")
                if isinstance(data, (bytes, bytearray)) and len(data) > 2048:
                    out.append((f"{p_idx + 1:04d}_{i_idx + 1:02d}_{name}", bytes(data)))
        except Exception:
            continue
        if len(out) >= _MAX_PANELS_PER_CHAPTER:
            break
    return out


def ingest_manual_files(
    job_id: str,
    files: list[tuple[str, bytes]],
    *,
    replace_existing: bool = True,
    settings: Settings | None = None,
) -> Studio3Job:
    """Ingest uploaded images, ZIP archives, or PDF files in natural reading order."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise FetchError(f"Studio 3 job {job_id!r} not found.")

    update_studio3_job_status(
        job_id,
        status="processing",
        progress=0.15,
        stage_message="Processing uploaded chapter files...",
        clear_errors=True,
        settings=cfg,
    )

    extracted_items: list[tuple[str, bytes]] = []
    sorted_uploads = sorted(files, key=lambda pair: _natural_key(pair[0]))

    for filename, payload in sorted_uploads:
        ext = Path(filename).suffix.lower()
        if ext == ".zip":
            extracted_items.extend(_extract_images_from_zip(payload))
        elif ext == ".pdf":
            extracted_items.extend(_extract_images_from_pdf(payload))
        elif ext in _IMAGE_EXTS:
            extracted_items.append((Path(filename).name, payload))

    if not extracted_items:
        update_studio3_job_status(
            job_id,
            status="failed",
            progress=0.0,
            stage_message="No valid images found in upload",
            error="Supported manual uploads: JPG, PNG, WebP, AVIF, ZIP of images, or PDF with embedded panels.",
            settings=cfg,
        )
        raise FetchError("No valid images found in uploaded files.")

    if replace_existing:
        for d in (dirs.raw_dir, dirs.panels_dir):
            for item in d.iterdir():
                if item.is_file():
                    item.unlink(missing_ok=True)
        existing_panels: list[PanelRecord] = []
        seen_hashes: set[str] = set()
        next_idx = 1
    else:
        existing_panels = list(job.panels)
        seen_hashes = {p.sha256 for p in existing_panels if p.sha256}
        next_idx = len(existing_panels) + 1

    new_panels: list[PanelRecord] = []
    filtered_small = 0
    filtered_dupes = 0

    for filename, payload in extracted_items[:_MAX_PANELS_PER_CHAPTER]:
        ext_hint = Path(filename).suffix.lower()
        rec, reason = _save_validated_panel_image(
            payload,
            raw_dir=dirs.raw_dir,
            panels_dir=dirs.panels_dir,
            panel_idx=next_idx,
            source_url=None,
            orig_ext_hint=ext_hint,
            seen_hashes=seen_hashes,
        )
        if rec is None:
            if reason == "duplicate":
                filtered_dupes += 1
            else:
                filtered_small += 1
            continue
        new_panels.append(rec)
        next_idx += 1

    all_panels = existing_panels + new_panels
    for order_i, p in enumerate(all_panels):
        p.order = order_i

    if not all_panels:
        update_studio3_job_status(
            job_id,
            status="failed",
            progress=0.0,
            stage_message="Uploaded images were filtered out",
            error="All uploaded images were smaller than 220x180px or unreadable.",
            settings=cfg,
        )
        raise FetchError("All uploaded images were too small or unreadable.")

    job = load_studio3_job(job_id, cfg) or job
    if job.name in ("Untitled Chapter", ""):
        first_base = Path(sorted_uploads[0][0]).stem.replace("_", " ").replace("-", " ").strip()
        job.name = first_base[:120] or "Uploaded Chapter"
    job.panels = all_panels
    job.fetch_stats = FetchStats(
        strategy="manual_upload",
        adapter="manual",
        candidates_found=len(extracted_items),
        filtered_ads_or_small=filtered_small,
        filtered_duplicates=filtered_dupes,
        kept_count=len(all_panels),
    )
    job.status = "done"
    job.progress = 1.0
    job.stage_message = f"Loaded {len(all_panels)} panels from manual upload."
    job.error = None
    job.blocked_reason = None
    saved = save_studio3_job(job, cfg)

    if any((p.height / max(1, p.width)) >= 2.65 for p in saved.panels):
        try:
            from viralcut.studio3.panels import process_and_slice_panels

            return process_and_slice_panels(job_id, settings=cfg)
        except Exception as slice_exc:
            _logger.warning("Auto-slice skipped after upload for %s: %s", job_id, slice_exc)
    return saved
