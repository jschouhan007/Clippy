"""FastAPI application factory and middleware configuration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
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

    app = FastAPI(
        title="ViralCut AI - ClipForge API",
        description="Local-first autonomous short-form video editing REST API.",
        version=__version__,
        lifespan=lifespan,
    )

    # Enable CORS for frontend development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)

    return app


app = create_app()
