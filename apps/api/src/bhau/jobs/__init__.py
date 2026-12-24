"""Scan jobs: running a scan away from the request that started it, and
carrying its progress to whoever is watching.

``board`` holds each job's progress, ``runner`` starts the scan on a thread
or queues it for the worker, ``tasks`` is what the worker does with a queued
scan, and ``worker`` is the Celery entry point (``npm run worker``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bhau.core.settings import Settings
from bhau.core.storage import BlobStore
from bhau.scan.pipeline import ScanPipeline

from .board import JobBoard, MemoryJobBoard, RedisJobBoard
from .runner import CeleryRunner, ScanRunner, ThreadRunner

if TYPE_CHECKING:
    from redis import Redis


def build_job_board(settings: Settings, client: Redis | None = None) -> JobBoard:
    """Redis when it is configured, so every process sees every job; this
    process's memory otherwise."""
    if not settings.redis_url:
        return MemoryJobBoard()

    from bhau.core.redis_client import redis_client

    return RedisJobBoard(client or redis_client(settings.redis_url))


def build_runner(
    settings: Settings, pipeline: ScanPipeline, board: JobBoard, store: BlobStore | None
) -> ScanRunner:
    """The worker when it is switched on; a thread in this process otherwise.

    Settings already refuse a worker without Redis or storage, so the checks
    here only guard against being handed parts that disagree with them.
    """
    if not settings.scan_worker:
        return ThreadRunner(pipeline, board)

    if store is None:
        raise RuntimeError("The scan worker needs a storage backend to hand uploads over")

    from .tasks import TASK, make_celery

    celery = make_celery(settings)

    def send(message: dict[str, str | None]) -> None:
        celery.send_task(TASK, args=[message])

    return CeleryRunner(store, send)


__all__ = [
    "JobBoard",
    "MemoryJobBoard",
    "RedisJobBoard",
    "ScanRunner",
    "build_job_board",
    "build_runner",
]
