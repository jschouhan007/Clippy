# Fix: yt-dlp SSL `CERTIFICATE_VERIFY_FAILED` (self signed certificate in certificate chain)

## Symptom
`POST /api/v1/projects/from-url` returns 400:
```
Video download failed: Failed to download video: ERROR: unable to download video data:
[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self signed certificate in
certificate chain (_ssl.c:992)
```

## Root cause
The error is raised by yt-dlp (surfaced as `yt_dlp.utils.DownloadError`) while establishing
the TLS connection to the upstream host. Python's `ssl`/OpenSSL trust store does not contain
the certificate authority that signed the presented chain. `self signed certificate in
certificate chain` is the classic signature of a **TLS-intercepting middlebox** (corporate
proxy, antivirus web-shield, Zscaler/Netskope/Kaspersky/ESET) on Windows 11 whose root CA is
installed in the **Windows** trust store but **not** in the CA bundle Python/OpenSSL uses.

Evidence in repo:
- `backend/src/viralcut/ingest/downloader.py` builds `ydl_opts` with **no** `ca_certs`,
  `nocheckcertificate`, or `client_certificate`; it never injects the OS trust store.
- No `certifi` / `truststore` / `SSL_CERT_FILE` handling exists anywhere (search: 0 hits).
- `pyproject.toml` has no explicit CA-bundle dependency (only `yt-dlp`).
- `.env.example` already references `VIRALCUT_YTDLP_COOKIES`, but `core/config.py` has **no**
  such field and the downloader ignores cookies -> existing config/doc drift.

## Constraints (AGENTS.md)
- Zero-cost only: all options below are free/OSS, nothing paid. OK.
- Never overwrite source: untouched (download target only).
- Engine-independent: the fix lives in the ingest/downloader option layer; no change to `EditPlan`.
- Resumable ops: unaffected.
- Windows 11 compat: no new shell strings.
- No mocking in production: production path executes real SSL config; tests may mock `yt_dlp`.

## Design (layered, secure-by-default)
Resolve the trust problem in this order; each is independently useful:

1. **OS trust store (recommended default).** If the optional `truststore` package is importable,
   call `truststore.inject_into_ssl()` in the downloader before constructing `YoutubeDL`.
   This makes Python use the Windows certificate store, which already contains the corporate
   root CA -> fixes the exact error with **no loss of verification**.
2. **Explicit CA bundle override.** New setting `ytdlp_ca_bundle: Path | None`. When set,
   pass `ydl_opts["ca_certs"] = str(path)` and also export `SSL_CERT_FILE` /
   `REQUESTS_CA_BUNDLE` for the process. Also accept a `certifi` fallback when available.
3. **Opt-in insecure escape hatch.** New setting `ytdlp_insecure: bool = False`. When true,
   set `ydl_opts["nocheckcertificate"] = True` and emit a loud WARNING log. Only for environments
   where the intercepting root CA cannot be exported. Default stays secure.

## Changes
- `backend/src/viralcut/core/config.py`: add `ytdlp_ca_bundle: Path | None = None` and
  `ytdlp_insecure: bool = False`; add `ytdlp_ca_bundle` to the `_expand_path` validator list.
- `backend/src/viralcut/ingest/downloader.py`: factor option building into a testable helper
  `build_ydl_ssl_opts(settings)`; guard-import `truststore`; accept `settings`/explicit kwargs.
  Keep `download_video` signature backward compatible (new optional keyword args, defaulting to
  `get_settings()`).
- `backend/src/viralcut/api/routes/projects.py`: pass the injected `settings` into
  `download_video(payload.url, dest_dir, settings=settings)`.
- `.env.example`: document `VIRALCUT_YTDLP_CA_BUNDLE` and `VIRALCUT_YTDLP_INSECURE`, plus the
  remedy to export the corporate root CA / install `truststore`.
- `backend/pyproject.toml`: add optional `ytdlp-trust` extra with `truststore>=0.9` (and
  optionally promote `certifi`) so the default install stays light.
- `backend/tests/test_downloader.py`: tests for `build_ydl_ssl_opts` (ca_certs set from bundle,
  nocheckcertificate set when insecure, secure by default), and that the mocked `YoutubeDL`
  receives the expected options.

## Optional / follow-up
- Implement the documented `ytdlp_cookies` setting to clear the `.env.example` drift.
- Broader hygiene: the working `.env` contains real API keys; recommend rotating and keeping
  only `.env.example` in VCS (outside this fix's scope).

## Verification
- `cd backend && python -m pytest tests/test_downloader.py -q`
- `cd backend && ruff check src tests && mypy src`
- Manual: `POST /api/v1/projects/from-url` on the affected Windows host.
