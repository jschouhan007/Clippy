"""Structured-ish logging configuration.

Configures the root ``viralcut`` logger with a console handler and a rotating
file handler that writes into the resolved log directory. The log level comes
from :class:`viralcut.core.config.Settings`.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path
from typing import Any

from .config import Settings, get_settings

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"
_ROOT_LOGGER_NAME = "viralcut"
_LOG_FILENAME = "viralcut.log"
_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
_BACKUP_COUNT = 3

_configured = False

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([\"']?(?:authorization|x-api-key|api[_-]?key)[\"']?\s*[:=]\s*[\"']?)[^\"'\s,;}\]]{8,}"),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{10,}\b"), "[REDACTED_OPENROUTER_KEY]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{10,}\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (
        re.compile(
            r"((?:VIRALCUT_(?:OPENROUTER|FISH|GROQ|LLM|STRIPE|GOOGLE|SESSION)[A-Z0-9_]*|OPENROUTER_API_KEY)\s*=\s*)[^\s'\"`]+"
        ),
        r"\1[REDACTED]",
    ),
)


def redact_secrets(text: str) -> str:
    """Scrub API keys, bearer tokens, and secret headers from log/error text."""
    if not text:
        return ""
    scrubbed = str(text)
    for pat, repl in _SECRET_PATTERNS:
        scrubbed = pat.sub(repl, scrubbed)
    return scrubbed


def redact_headers(headers: dict[str, Any] | None) -> dict[str, Any]:
    """Return a copy of HTTP headers with Authorization / key headers redacted."""
    if not headers:
        return {}
    sensitive = {"authorization", "x-api-key", "api-key", "proxy-authorization", "cookie", "set-cookie"}
    return {
        k: ("[REDACTED]" if str(k).strip().lower() in sensitive else v)
        for k, v in headers.items()
    }


class _SecretRedactionFilter(logging.Filter):
    """Logging filter that strips credential values from formatted messages & args."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed = redact_secrets(rendered)
            if scrubbed != rendered:
                record.msg = scrubbed
                record.args = ()
            if record.exc_info and record.exc_text:
                record.exc_text = redact_secrets(record.exc_text)
        except Exception:
            pass
        return True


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
    redactor = _SecretRedactionFilter()

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    console.addFilter(redactor)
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
        file_handler.addFilter(redactor)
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
