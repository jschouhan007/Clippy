"""FastAPI application factory and middleware configuration (offline local studio)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hmac
import inspect
import os
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from viralcut import __version__
from viralcut.api.routes import api_router
from viralcut.core.config import get_settings
from viralcut.core.resources import apply_opencv_thread_cap, configure_compute_env
from viralcut.projects.db import init_db
from viralcut.workers.worker_loop import start_worker_loop, stop_worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown lifecycle."""
    settings = get_settings()
    configure_compute_env(getattr(settings, "cpu_threads", 0) or None)
    apply_opencv_thread_cap()
    init_db(settings.resolved_database_url())
    if settings.worker_enabled:
        await start_worker_loop(settings)
    try:
        yield
    finally:
        await stop_worker_loop()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    fastapi_kwargs: dict[str, Any] = {
        "title": "ClipCat AI Local Studio API",
        "description": "100% offline local autonomous short-form video editing REST API.",
        "version": __version__,
        "lifespan": lifespan,
    }
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        fastapi_kwargs["telemetry"] = {
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
            "auto_configure": False,
        }

    app = FastAPI(**fastapi_kwargs)

    remote_token = os.environ.get("VIRALCUT_REMOTE_TOKEN", "").strip()

    @app.middleware("http")
    async def local_loopback_guard_middleware(request: Request, call_next: Any) -> Response:
        """Protect local studio (loopback guard) and remote Colab tunnel (Bearer/query token)."""
        if remote_token:
            if request.method != "OPTIONS":
                auth_header = request.headers.get("authorization", "").strip()
                presented = ""
                if auth_header.lower().startswith("bearer "):
                    presented = auth_header[7:].strip()
                if not presented:
                    presented = request.query_params.get("token", "").strip()
                if not presented or not hmac.compare_digest(presented, remote_token):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Invalid or missing remote Colab access token."},
                    )
        else:
            allow_lan = os.environ.get("VIRALCUT_ALLOW_LAN", "").strip().lower() in {"1", "true", "yes"}
            settings_now = get_settings()
            if not allow_lan and settings_now.environment != "production":
                loopback_hosts = {"127.0.0.1", "::1", "[::1]", "localhost", "testclient", "testserver"}

                def _extract_host(raw: str) -> str:
                    val = raw.strip().lower()
                    if val.startswith("["):
                        end = val.find("]")
                        return val[: end + 1] if end != -1 else val
                    return val.split(":", 1)[0]

                client_host = (request.client.host if request.client else "") or ""
                if client_host and client_host.lower() not in loopback_hosts:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Local studio API only accepts loopback connections."},
                    )

                host_hdr = request.headers.get("host")
                if host_hdr and _extract_host(host_hdr) not in loopback_hosts:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Invalid Host header for local studio API."},
                    )

                fwd_host = request.headers.get("x-forwarded-host")
                if fwd_host:
                    first_fwd_host = fwd_host.split(",", 1)[0].strip()
                    if first_fwd_host and _extract_host(first_fwd_host) not in loopback_hosts:
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "Forwarded LAN proxy access is blocked in local mode."},
                        )

                fwd_for = request.headers.get("x-forwarded-for")
                if fwd_for:
                    for hop in fwd_for.split(","):
                        h = hop.strip().lower()
                        if h and h not in loopback_hosts:
                            return JSONResponse(
                                status_code=403,
                                content={"detail": "Forwarded non-loopback client IP is blocked in local mode."},
                            )

                origin_hdr = request.headers.get("origin")
                if origin_hdr:
                    parsed_origin = urlparse(origin_hdr)
                    origin_host = (parsed_origin.hostname or "").lower()
                    if origin_host and origin_host not in {"127.0.0.1", "localhost", "::1"}:
                        return JSONResponse(
                            status_code=403,
                            content={"detail": "Untrusted Origin blocked in local studio mode."},
                        )

        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    # Outermost CORS middleware: handles OPTIONS preflight & decorates 401/403 responses
    extra_origins = [
        o.strip().rstrip("/")
        for o in os.environ.get("VIRALCUT_CORS_ORIGINS", "").split(",")
        if o.strip()
    ]
    cors_regex = (
        r"^(http://(localhost|127\.0\.0\.1)(:\d+)?|https://[a-z0-9-]+(\.[a-z0-9-]+)*\.vercel\.app|https://[a-z0-9-]+\.trycloudflare\.com)$"
        if remote_token
        else r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            *extra_origins,
        ],
        allow_origin_regex=cors_regex,
        allow_credentials=not bool(remote_token),
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    app.include_router(api_router)

    return app


app = create_app()
