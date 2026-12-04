"""Lightweight in-process worker loop (Phase 5).

A single :class:`asyncio` task started by the API on boot that drains the local
SQLite job queue via :mod:`viralcut.workers.scheduler`. There is **no external
broker** (no Redis/RabbitMQ/Celery) — everything is SQLite + asyncio, so it stays
zero-cost and Windows-11-native.

Because pipeline stages (FFmpeg renders) are blocking, each claimed job is run in
a thread via :func:`asyncio.to_thread` so the event loop stays responsive.

Handlers are registered per *stage* name by the layer that owns the work (the API
registers the ``render`` handler). This keeps :mod:`viralcut.workers` free of any
import dependency on the rendering stack.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import uuid
from collections.abc import Callable
from typing import Any

from viralcut.core.config import Settings, get_settings
from viralcut.core.logging import get_logger
from viralcut.workers.scheduler import JobRecord, JobScheduler

_logger = get_logger("workers.loop")

#: A handler receives the job payload and its record, and raises on failure.
JobHandler = Callable[[dict[str, Any], JobRecord], None]

_HANDLERS: dict[str, JobHandler] = {}
_HANDLERS_LOCK = threading.Lock()


def register_handler(stage: str, handler: JobHandler) -> None:
    """Register (or replace) the handler for ``stage``."""
    with _HANDLERS_LOCK:
        _HANDLERS[stage] = handler


def get_handler(stage: str) -> JobHandler | None:
    """Return the handler registered for ``stage``, or ``None``."""
    with _HANDLERS_LOCK:
        return _HANDLERS.get(stage)


def clear_handlers() -> None:
    """Remove every registered handler (primarily for tests)."""
    with _HANDLERS_LOCK:
        _HANDLERS.clear()


class WorkerLoop:
    """Polls the job queue and executes due jobs in-process.

    The loop is deliberately simple: claim one due job (honouring admission
    control), dispatch it to the registered handler, then mark it done or failed
    (which retries with backoff, or dead-letters once attempts are exhausted).
    """

    def __init__(
        self,
        *,
        database_url: str | None = None,
        max_concurrent: int = 2,
        poll_interval: float = 1.0,
        backoff_seconds: float = 5.0,
        max_attempts: int | None = None,
        worker_id: str | None = None,
        stale_lock_seconds: float = 3600.0,
    ) -> None:
        self._database_url = database_url
        self._max_concurrent = max(1, max_concurrent)
        self._poll_interval = max(0.01, poll_interval)
        self._backoff_seconds = backoff_seconds
        self._max_attempts = max_attempts
        self._worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self._stale_lock_seconds = float(stale_lock_seconds)
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._running = False

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> WorkerLoop:
        """Build a loop configured from :class:`Settings`."""
        settings = settings or get_settings()
        return cls(
            database_url=settings.resolved_database_url(),
            max_concurrent=settings.max_concurrent_renders,
            poll_interval=settings.worker_poll_interval_seconds,
            backoff_seconds=settings.job_retry_backoff_seconds,
            max_attempts=settings.job_max_attempts,
            stale_lock_seconds=getattr(settings, "job_stale_lock_seconds", 3600.0),
        )

    # -- core -----------------------------------------------------------
    def _scheduler(self) -> JobScheduler:
        return JobScheduler(database_url=self._database_url, worker_id=self._worker_id)

    def process_once(self) -> JobRecord | None:
        """Claim and run a single due job; returns it, or ``None`` when idle.

        Blocking by design (that is why the async loop calls it via a thread).
        Exceptions from the handler are captured and turned into a retry /
        dead-letter, never propagated, so the loop cannot crash.
        """
        scheduler = self._scheduler()
        record = scheduler.claim_next_due(
            max_concurrent=self._max_concurrent,
            stale_lock_seconds=self._stale_lock_seconds,
        )
        if record is None:
            return None

        handler = get_handler(record.stage)
        if handler is None:
            _logger.warning(
                "No handler registered for stage '%s' (job %s); retrying later",
                record.stage,
                record.id,
            )
            scheduler.fail(
                record.id,
                error=f"No handler registered for stage '{record.stage}'",
                max_attempts=self._max_attempts,
                backoff_seconds=self._backoff_seconds,
            )
            return record

        stop_hb = threading.Event()
        hb_interval = max(5.0, min(60.0, self._stale_lock_seconds / 4.0))

        def _heartbeat_worker() -> None:
            while not stop_hb.wait(hb_interval):
                try:
                    scheduler.heartbeat(record.id)
                except Exception:
                    _logger.debug("Worker heartbeat failed for job %s", record.id, exc_info=True)

        hb_thread = threading.Thread(target=_heartbeat_worker, daemon=True, name=f"hb-{record.id[:8]}")
        hb_thread.start()
        try:
            handler(record.payload or {}, record)
        except Exception as exc:
            _logger.exception("Job %s (stage=%s) failed: %s", record.id, record.stage, exc)
            scheduler.fail(
                record.id,
                error=str(exc),
                max_attempts=self._max_attempts,
                backoff_seconds=self._backoff_seconds,
            )
        else:
            scheduler.complete(record.id)
        finally:
            stop_hb.set()
            hb_thread.join(timeout=0.5)
        return record

    # -- async loop -----------------------------------------------------
    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> asyncio.Task[None]:
        """Start the loop as an asyncio task (no-op if already running)."""
        if self._task is not None and not self._task.done():
            return self._task
        self._running = True
        self._stop_event = asyncio.Event()
        loop = asyncio.get_event_loop()
        self._task = loop.create_task(self._run_pool())
        _logger.info(
            "Worker loop started (worker_id=%s, max_concurrent=%d)",
            self._worker_id,
            self._max_concurrent,
        )
        return self._task

    async def stop(self, timeout: float = 5.0) -> None:
        """Signal workers to stop, drain in-flight jobs briefly, then cancel if needed."""
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=max(0.1, float(timeout)))
            except asyncio.TimeoutError:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            except asyncio.CancelledError:
                pass
        _logger.info("Worker loop stopped (worker_id=%s)", self._worker_id)

    async def _run_pool(self) -> None:
        workers = [
            asyncio.create_task(self._run(slot))
            for slot in range(self._max_concurrent)
        ]
        try:
            await asyncio.gather(*workers)
        except asyncio.CancelledError:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            raise

    async def _run(self, slot: int = 0) -> None:
        stop_event = self._stop_event
        while self._running:
            try:
                worked = await asyncio.to_thread(self.process_once)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _logger.exception("Worker loop (slot=%d) iteration error: %s", slot, exc)
                worked = None
            if not self._running:
                break
            if worked is None:
                if stop_event is not None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=self._poll_interval)
                        break
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(self._poll_interval)


# ---------------------------------------------------------------------------
# Process-wide singleton (started/stopped by the API lifespan)
# ---------------------------------------------------------------------------
_loop: WorkerLoop | None = None


def get_worker_loop(settings: Settings | None = None) -> WorkerLoop:
    """Return (and memoise) the process-wide worker loop."""
    global _loop
    if _loop is None:
        _loop = WorkerLoop.from_settings(settings)
    return _loop


async def start_worker_loop(settings: Settings | None = None) -> WorkerLoop:
    """Start the process-wide worker loop."""
    loop = get_worker_loop(settings)
    loop.start()
    return loop


async def stop_worker_loop() -> None:
    """Stop the process-wide worker loop, if running."""
    global _loop
    if _loop is not None:
        await _loop.stop()
        _loop = None


__all__ = [
    "JobHandler",
    "WorkerLoop",
    "clear_handlers",
    "get_handler",
    "get_worker_loop",
    "register_handler",
    "start_worker_loop",
    "stop_worker_loop",
]
