"""FastAPI application factory and middleware configuration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import inspect
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from viralcut import __version__
from viralcut.api.routes import api_router
from viralcut.core.config import get_settings
from viralcut.projects.db import init_db
from viralcut.workers.worker_loop import start_worker_loop, stop_worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown lifecycle.

    When ``worker_enabled`` is true, a lightweight in-process asyncio worker loop
    is started to drain the local SQLite job queue (no external broker). It is
    opt-in (default off) so existing synchronous behaviour stays stable.
    """
    settings = get_settings()
    init_db(settings.resolved_database_url())
    if settings.worker_enabled:
        await start_worker_loop(settings)
    try:
        yield
    finally:
        await stop_worker_loop()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    fastapi_kwargs: dict[str, Any] = {
        "title": "ClipCat AI API",
        "description": "Local-first autonomous short-form video editing REST API.",
        "version": __version__,
        "lifespan": lifespan,
    }
    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        # Disable FastAPI native OpenTelemetry ASGI wrapper so platform OTEL_* env vars
        # cannot trigger mismatched opentelemetry-api logger signatures in production.
        fastapi_kwargs["telemetry"] = {
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
            "auto_configure": False,
        }

    app = FastAPI(**fastapi_kwargs)

    # Enable CORS for frontend development and cross-origin deployments
    allowed_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
    for raw_pub in (settings.public_app_url or "").split(","):
        candidate = raw_pub.strip().rstrip("/")
        if not candidate:
            continue
        parsed = urlsplit(candidate)
        origin = (
            f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
            if parsed.scheme and parsed.netloc
            else candidate
        )
        if origin and origin not in allowed_origins:
            allowed_origins.append(origin)
    cors_regex = (settings.cors_origin_regex or "").strip() or None
    if cors_regex is None and settings.environment != "production":
        cors_regex = r"^https://[a-zA-Z0-9-]+\.vercel\.app$"
    cors_kwargs: dict[str, Any] = {
        "allow_origins": allowed_origins,
        "allow_origin_regex": cors_regex,
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }
    if "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters:
        cors_kwargs["allow_private_network"] = settings.environment != "production"
    app.add_middleware(CORSMiddleware, **cors_kwargs)

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; frame-ancestors 'none'",
        )
        if settings.environment == "production" or request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if (
            request.headers.get("access-control-request-private-network", "").lower() == "true"
            and "access-control-allow-origin" in response.headers
        ):
            response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response

    app.include_router(api_router)

    return app


app = create_app()
