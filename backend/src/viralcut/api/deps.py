"""FastAPI dependency injection utilities."""

from __future__ import annotations

from collections.abc import Generator
from sqlalchemy.orm import Session

from viralcut.core.config import Settings, get_settings
from viralcut.projects.db import get_session_factory


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and ensure it is closed."""
    settings = get_settings()
    session_factory = get_session_factory(settings.resolved_database_url())
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def get_current_settings() -> Settings:
    """Return the application settings."""
    return get_settings()
