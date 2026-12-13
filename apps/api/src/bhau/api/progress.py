"""Carrying stage events from a running scan to the browser watching it.

A scan takes the better part of a minute and the plan's scan page reports
each step as it finishes. The pipeline already emits those events through a
callback; this is the queue between the thread running the scan and the
request streaming them out.

**This is in-memory, and that is a real limit, not an oversight.** A second
API worker process has its own copy of this registry and knows nothing about
a scan running in the first, so a browser that reconnects to the wrong worker
sees no events -- the scan still completes and the result is still readable,
but the live progress stops. That is survivable for a single process and not
for a fleet, and the fix is the Celery worker and Redis the plan already
calls for. Writing it against Redis now would be building the distributed
version of a queue before there is a second process to distribute to.

The deliberate consequence of that choice: a job is dropped as soon as its
stream ends or it is collected, so a long-running service does not
accumulate finished scans in memory.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from bhau.scan.pipeline import ScanReport, StageEvent

logger = logging.getLogger(__name__)

# How long a finished job stays readable before being swept.
#
# Long enough for a browser that lost its connection to come back and collect
# the result; short enough that nothing accumulates.
JOB_RETENTION = timedelta(minutes=10)

# Bounds the queue so a client that never reads cannot grow it without limit.
# Seven stages produce seven events, so this is generous by an order of
# magnitude and will only ever be hit by a bug.
_MAX_PENDING = 64


@dataclass
class Job:
    """One scan in flight, and whatever it has produced so far."""

    id: UUID
    user_id: UUID
    events: queue.Queue[StageEvent | None] = field(
        default_factory=lambda: queue.Queue(_MAX_PENDING)
    )
    report: ScanReport | None = None
    error: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    @property
    def is_finished(self) -> bool:
        return self.finished_at is not None

    def publish(self, event: StageEvent) -> None:
        try:
            self.events.put_nowait(event)
        except queue.Full:
            # Losing a progress line is not worth blocking the scan for.
            logger.warning("progress queue full for job %s, dropping an event", self.id)

    def finish(self, report: ScanReport | None = None, error: str | None = None) -> None:
        self.report = report
        self.error = error
        self.finished_at = datetime.now(UTC)
        # None is the sentinel that closes the stream, so a reader blocked on
        # get() wakes up rather than waiting out its timeout.
        self.events.put(None)


class JobRegistry:
    """The jobs this process is running.

    Locked rather than lock-free: the contents change once per scan and are
    read once per connected browser, so contention is not a concern and a
    plain lock is easier to be sure about.
    """

    def __init__(self, retention: timedelta = JOB_RETENTION) -> None:
        self._jobs: dict[UUID, Job] = {}
        self._lock = threading.Lock()
        self._retention = retention

    def create(self, user_id: UUID) -> Job:
        job = Job(id=uuid4(), user_id=user_id)
        with self._lock:
            self._sweep()
            self._jobs[job.id] = job
        return job

    def get(self, job_id: UUID, user_id: UUID) -> Job | None:
        """One job, if it belongs to this user.

        Ownership is checked here rather than by the caller for the same
        reason it is checked in the database layer: a job id in a URL is
        guessable-looking, and a stream of somebody else's scan progress
        leaks what they are shopping for.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            return job if job is not None and job.user_id == user_id else None

    def running_for(self, user_id: UUID) -> int:
        """How many of this user's scans are still going.

        A scan holds a thread for most of a minute and spends from a daily
        allowance, so a page that retries on error could otherwise start a
        dozen and leave the service answering nothing else.
        """
        with self._lock:
            self._sweep()
            return sum(
                1 for job in self._jobs.values() if job.user_id == user_id and not job.is_finished
            )

    def discard(self, job_id: UUID) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def _sweep(self) -> None:
        """Drop jobs nobody is coming back for. Caller holds the lock."""
        cutoff = datetime.now(UTC) - self._retention
        stale = [
            job_id
            for job_id, job in self._jobs.items()
            if job.finished_at is not None and job.finished_at < cutoff
        ]
        for job_id in stale:
            del self._jobs[job_id]

        if stale:
            logger.info("swept %d finished job(s)", len(stale))


def stream(job: Job, *, heartbeat: float = 15.0) -> Iterator[str]:
    """Server-sent events for one job.

    Heartbeats matter more than they look. A scan can spend forty seconds
    inside the search stage without emitting anything, and proxies close
    connections that go quiet -- so a comment line goes out on a timer to keep
    the connection open through the longest stage.
    """
    yield _sse("open", {"job": str(job.id)})

    while True:
        try:
            event = job.events.get(timeout=heartbeat)
        except queue.Empty:
            # A comment line. Clients ignore it; proxies see traffic.
            yield ": still working\n\n"
            continue

        if event is None:
            break

        yield _sse(
            "stage",
            {
                "stage": event.stage.value,
                "status": event.status.value,
                "detail": event.detail,
            },
        )

    if job.error is not None:
        yield _sse("failed", {"reason": job.error})
    elif job.report is not None:
        yield _sse(
            "done",
            {
                "scan": str(job.report.scan_id),
                "status": job.report.status.value,
                "cached": job.report.was_cached,
            },
        )
    else:
        yield _sse("failed", {"reason": "The scan ended without a result"})


def _sse(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"
