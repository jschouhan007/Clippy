"""FastAPI application factory and middleware configuration (offline local studio)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import inspect
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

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

    # Localhost CORS for Next.js web UI and Electron desktop shell
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    app.include_router(api_router)

    return app


app = create_app()
