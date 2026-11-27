"""Structured-ish logging configuration.

Configures the root ``viralcut`` logger with a console handler and a rotating
file handler that writes into the resolved log directory. The log level comes
from :class:`viralcut.core.config.Settings`.
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from .config import Settings, get_settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"
_ROOT_LOGGER_NAME = "viralcut"
_LOG_FILENAME = "viralcut.log"
_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
_BACKUP_COUNT = 3

_configured = False


def configure_logging(
    settings: Settings | None = None,
    *,
    force: bool = False,
    log_dir: Path | None = None,
) -> logging.Logger:
    """Configure and return the ``viralcut`` root logger.

    Idempotent unless ``force`` is true. Adds a console handler always and a
    rotating file handler when a writable log directory is available (the file
    handler is skipped silently if the directory cannot be created).
    """
    global _configured

    settings = settings or get_settings()
    logger = logging.getLogger(_ROOT_LOGGER_NAME)

    if _configured and not force:
        return logger

    level = getattr(logging, settings.log_level, logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    # Reset handlers when forced so repeated configuration does not duplicate.
    if force:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    logger.addHandler(console)

    target_dir = log_dir or settings.resolved_log_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            target_dir / _LOG_FILENAME,
            maxBytes=_MAX_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # A read-only or unavailable log dir must never crash the app.
        logger.debug("File logging disabled: cannot write to %s", target_dir)

    _configured = True
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a namespaced logger under the ``viralcut`` hierarchy.

    The logger is configured lazily on first use.
    """
    configure_logging()
    if not name or name == _ROOT_LOGGER_NAME:
        return logging.getLogger(_ROOT_LOGGER_NAME)
    if not name.startswith(f"{_ROOT_LOGGER_NAME}."):
        name = f"{_ROOT_LOGGER_NAME}.{name}"
    return logging.getLogger(name)
