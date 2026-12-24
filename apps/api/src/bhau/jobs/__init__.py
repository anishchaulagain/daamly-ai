"""Scan jobs: running a scan away from the request that started it, and
carrying its progress to whoever is watching.

``board`` holds each job's progress.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bhau.core.settings import Settings

from .board import JobBoard, MemoryJobBoard, RedisJobBoard

if TYPE_CHECKING:
    from redis import Redis


def build_job_board(settings: Settings, client: Redis | None = None) -> JobBoard:
    """Redis when it is configured, so every process sees every job; this
    process's memory otherwise."""
    if not settings.redis_url:
        return MemoryJobBoard()

    from bhau.core.redis_client import redis_client

    return RedisJobBoard(client or redis_client(settings.redis_url))


__all__ = ["JobBoard", "MemoryJobBoard", "RedisJobBoard", "build_job_board"]
