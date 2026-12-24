"""Where a running scan leaves its progress for whoever is watching.

A scan takes the better part of a minute and the scan page reports each step
as it finishes. The pipeline emits those steps through a callback; the board
is what sits between whatever runs the scan and the request streaming the
steps to the browser.

Two boards, one interface:

* ``MemoryJobBoard`` holds jobs in this process. It is all a single API
  process running scans on its own threads needs, and it needs nothing else
  running.
* ``RedisJobBoard`` holds them in Redis. A scan running on the Celery worker
  reports here, and any API process can stream it -- so a browser that
  reconnects to a different process, or to the same one after a restart,
  still sees the scan through.

Both keep every message a job has produced, in order, each with an id. A
reader asks for the messages after the last id it saw. That is what lets a
dropped connection pick up where it left off (the browser sends the id back
as ``Last-Event-ID``) rather than starting the scan's story again or missing
its end.

A job is dropped some minutes after it finishes, so neither board
accumulates finished scans.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from bhau.scan.pipeline import ScanReport, StageEvent

if TYPE_CHECKING:
    from redis import Redis

logger = logging.getLogger(__name__)

# How long a finished job stays readable.
#
# Long enough for a browser that lost its connection to come back and collect
# the result; short enough that nothing accumulates.
JOB_RETENTION = timedelta(minutes=10)

# The longest a scan is expected to run. Past this a job that never finished
# is taken to have died with whatever was running it -- a worker killed
# mid-scan cannot say so -- and stops counting against the user's limit on
# scans in flight.
MAX_RUNTIME = timedelta(minutes=15)

# Seven stages produce seven events, so this is generous by an order of
# magnitude. It only bounds a bug that publishes in a loop.
MAX_MESSAGES = 64

STAGE = "stage"
DONE = "done"
FAILED = "failed"


class BoardUnavailableError(RuntimeError):
    """The board could not be reached, so no scan can be started or followed."""


@dataclass(frozen=True, slots=True)
class Message:
    """One line of a job's progress, as the stream sends it."""

    id: str
    event: str
    data: dict[str, object]

    @property
    def is_final(self) -> bool:
        return self.event != STAGE


def stage_message(event: StageEvent) -> tuple[str, dict[str, object]]:
    return STAGE, {
        "stage": event.stage.value,
        "status": event.status.value,
        "detail": event.detail,
    }


def final_message(report: ScanReport | None, error: str | None) -> tuple[str, dict[str, object]]:
    if error is not None:
        return FAILED, {"reason": error}
    if report is not None:
        return DONE, {
            "scan": str(report.scan_id),
            "status": report.status.value,
            "cached": report.was_cached,
        }
    return FAILED, {"reason": "The scan ended without a result"}


class JobBoard(Protocol):
    def create(self, user_id: UUID) -> UUID:
        """Open a job for this user and return its id."""
        ...

    def owns(self, job_id: UUID, user_id: UUID) -> bool:
        """Whether the job exists and is this user's.

        Ownership is checked by the board rather than left to the caller for
        the same reason it is checked in the database layer: a job id in a
        URL looks guessable, and a stream of somebody's scan progress leaks
        what they are shopping for.
        """
        ...

    def running_for(self, user_id: UUID) -> int:
        """How many of this user's jobs have not finished."""
        ...

    def publish(self, job_id: UUID, event: StageEvent) -> None: ...

    def finish(
        self, job_id: UUID, *, report: ScanReport | None = None, error: str | None = None
    ) -> None:
        """Close the job with its result or the reason it has none."""
        ...

    def read(self, job_id: UUID, after: str | None, timeout: float) -> list[Message]:
        """The messages after ``after`` (all of them when None).

        Waits up to ``timeout`` seconds for one to arrive, and returns an
        empty list if none does.
        """
        ...


@dataclass
class _Job:
    user_id: UUID
    messages: list[Message] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None


class MemoryJobBoard:
    """The jobs this process is running.

    Locked rather than lock-free: the contents change a handful of times per
    scan and are read once per connected browser, so contention is not a
    concern and a plain lock is easier to be sure about. One condition wakes
    every waiting reader on any message, and each checks whether the message
    was its own -- simpler than a condition per job, and the number of
    readers is the number of open scan pages.
    """

    def __init__(
        self, retention: timedelta = JOB_RETENTION, max_runtime: timedelta = MAX_RUNTIME
    ) -> None:
        self._jobs: dict[UUID, _Job] = {}
        self._changed = threading.Condition()
        self._retention = retention
        self._max_runtime = max_runtime

    def create(self, user_id: UUID) -> UUID:
        job_id = uuid4()
        with self._changed:
            self._sweep()
            self._jobs[job_id] = _Job(user_id=user_id)
        return job_id

    def owns(self, job_id: UUID, user_id: UUID) -> bool:
        with self._changed:
            job = self._jobs.get(job_id)
            return job is not None and job.user_id == user_id

    def running_for(self, user_id: UUID) -> int:
        with self._changed:
            self._sweep()
            stalled = datetime.now(UTC) - self._max_runtime
            return sum(
                1
                for job in self._jobs.values()
                if job.user_id == user_id and job.finished_at is None and job.started_at >= stalled
            )

    def publish(self, job_id: UUID, event: StageEvent) -> None:
        self._append(job_id, *stage_message(event))

    def finish(
        self, job_id: UUID, *, report: ScanReport | None = None, error: str | None = None
    ) -> None:
        self._append(job_id, *final_message(report, error))

    def read(self, job_id: UUID, after: str | None, timeout: float) -> list[Message]:
        seen = _position(after)
        with self._changed:
            self._changed.wait_for(lambda: self._count(job_id) > seen, timeout=timeout)
            job = self._jobs.get(job_id)
            return [] if job is None else job.messages[seen:]

    def _count(self, job_id: UUID) -> int:
        job = self._jobs.get(job_id)
        return 0 if job is None else len(job.messages)

    def _append(self, job_id: UUID, event: str, data: dict[str, object]) -> None:
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None or job.finished_at is not None:
                return

            final = event != STAGE
            if not final and len(job.messages) >= MAX_MESSAGES - 1:
                # The last slot is kept for the result, so a flood of progress
                # can never cost the browser the end of the scan.
                logger.warning("job %s has too many messages, dropping one", job_id)
                return

            job.messages.append(Message(str(len(job.messages) + 1), event, data))
            if final:
                job.finished_at = datetime.now(UTC)
            self._changed.notify_all()

    def _sweep(self) -> None:
        """Drop jobs nobody is coming back for. Caller holds the lock."""
        now = datetime.now(UTC)
        stale = [
            job_id
            for job_id, job in self._jobs.items()
            if (job.finished_at is not None and job.finished_at < now - self._retention)
            or job.started_at < now - self._max_runtime - self._retention
        ]
        for job_id in stale:
            del self._jobs[job_id]

        if stale:
            logger.info("swept %d finished job(s)", len(stale))


def _position(after: str | None) -> int:
    """A memory board's message ids are 1, 2, 3...; anything else reads from
    the start, which repeats a few lines rather than losing any."""
    if after is None:
        return 0
    try:
        return max(0, int(after))
    except ValueError:
        return 0


class RedisJobBoard:
    """Jobs held in Redis, readable from any process.

    Per job:

    * ``<prefix>:<job>`` -- a hash with the owner.
    * ``<prefix>:<job>:events`` -- a stream of messages. A stream rather than
      pub/sub because pub/sub forgets: a browser that connects a second after
      the scan published would miss that step, and one that reconnects would
      miss everything in between. A stream is read from an id, which is
      exactly what ``Last-Event-ID`` needs.

    Per user, ``<prefix>:running:<user>`` is a sorted set of unfinished job
    ids scored by start time, so jobs whose worker died age out of the count.

    Everything expires: a job's keys ``MAX_RUNTIME`` plus the retention after
    it starts, or the retention after it finishes.
    """

    def __init__(
        self,
        client: Redis,
        *,
        prefix: str = "bhau:jobs",
        retention: timedelta = JOB_RETENTION,
        max_runtime: timedelta = MAX_RUNTIME,
    ) -> None:
        self._redis = client
        self._prefix = prefix
        self._retention = int(retention.total_seconds())
        self._max_runtime = int(max_runtime.total_seconds())

    def _job_key(self, job_id: UUID) -> str:
        return f"{self._prefix}:{job_id}"

    def _events_key(self, job_id: UUID) -> str:
        return f"{self._prefix}:{job_id}:events"

    def _running_key(self, user_id: UUID) -> str:
        return f"{self._prefix}:running:{user_id}"

    def create(self, user_id: UUID) -> UUID:
        from redis import RedisError

        job_id = uuid4()
        ttl = self._max_runtime + self._retention
        try:
            with self._redis.pipeline() as pipe:
                pipe.hset(self._job_key(job_id), mapping={"user": str(user_id)})
                pipe.expire(self._job_key(job_id), ttl)
                pipe.zadd(self._running_key(user_id), {str(job_id): time.time()})
                pipe.expire(self._running_key(user_id), ttl)
                pipe.execute()
        except RedisError as exc:
            raise BoardUnavailableError(str(exc)) from exc
        return job_id

    def owns(self, job_id: UUID, user_id: UUID) -> bool:
        from redis import RedisError

        try:
            owner = self._redis.hget(self._job_key(job_id), "user")
        except RedisError as exc:
            raise BoardUnavailableError(str(exc)) from exc
        return owner == str(user_id)

    def running_for(self, user_id: UUID) -> int:
        from redis import RedisError

        key = self._running_key(user_id)
        try:
            with self._redis.pipeline() as pipe:
                pipe.zremrangebyscore(key, "-inf", time.time() - self._max_runtime)
                pipe.zcard(key)
                _, count = pipe.execute()
        except RedisError as exc:
            raise BoardUnavailableError(str(exc)) from exc
        return int(count)

    def publish(self, job_id: UUID, event: StageEvent) -> None:
        self._append(job_id, *stage_message(event))

    def finish(
        self, job_id: UUID, *, report: ScanReport | None = None, error: str | None = None
    ) -> None:
        from redis import RedisError

        self._append(job_id, *final_message(report, error))

        try:
            owner = self._redis.hget(self._job_key(job_id), "user")
            with self._redis.pipeline() as pipe:
                if owner is not None:
                    pipe.zrem(self._running_key(UUID(str(owner))), str(job_id))
                pipe.expire(self._job_key(job_id), self._retention)
                pipe.expire(self._events_key(job_id), self._retention)
                pipe.execute()
        except RedisError:
            # The keys still expire on their own and the count ages out, so
            # this costs the user a scan slot for a while, not the result.
            logger.exception("could not close job %s", job_id)

    def read(self, job_id: UUID, after: str | None, timeout: float) -> list[Message]:
        from redis import RedisError

        try:
            # The client's stubs type replies as a union of everything any
            # command can return; this one is [(stream, [(id, fields)])].
            reply: Any = self._redis.xread(
                {self._events_key(job_id): after or "0-0"},
                # BLOCK 0 waits forever; a heartbeat needs the read to return.
                block=max(1, int(timeout * 1000)),
            )
        except RedisError as exc:
            raise BoardUnavailableError(str(exc)) from exc

        messages = []
        for _stream, entries in reply or []:
            for entry_id, fields in entries:
                messages.append(
                    Message(
                        id=str(entry_id),
                        event=str(fields["event"]),
                        data=json.loads(fields["data"]),
                    )
                )
        return messages

    def _append(self, job_id: UUID, event: str, data: dict[str, object]) -> None:
        """Add a message. Called from the worker, where a failure to report
        progress must never fail the scan itself -- so it is logged here."""
        from redis import RedisError

        key = self._events_key(job_id)
        try:
            self._redis.xadd(
                key,
                {"event": event, "data": json.dumps(data)},
                maxlen=MAX_MESSAGES,
                approximate=False,
            )
            self._redis.expire(key, self._max_runtime + self._retention)
        except RedisError:
            logger.exception("could not report progress for job %s", job_id)
