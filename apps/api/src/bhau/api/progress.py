"""Streaming a job's progress to the browser as server-sent events.

The job board (``bhau.jobs.board``) holds what each scan has reported; this
turns it into an SSE response. Every message goes out with an ``id:`` line,
and a reconnecting client that sends the last one back as ``Last-Event-ID``
gets only what it missed -- which, when the board is Redis, holds even if it
reconnects to a different API process or to this one after a restart.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from uuid import UUID

from bhau.jobs.board import BoardUnavailableError, JobBoard

# Proxies close connections that go quiet, and a scan can spend forty seconds
# inside the search stage without reporting anything. A comment line goes out
# this often to keep the connection open.
HEARTBEAT_SECONDS = 15.0

# How long without a single message before the stream stops waiting. Far
# above the quietest stage; reached only when whatever ran the scan died
# without being able to say so.
STALL_SECONDS = 5 * 60.0


def stream(
    board: JobBoard,
    job_id: UUID,
    *,
    after: str | None = None,
    heartbeat: float = HEARTBEAT_SECONDS,
    stall: float = STALL_SECONDS,
) -> Iterator[str]:
    """Server-sent events for one job, from just after ``after``."""
    if after is None:
        yield _sse("open", {"job": str(job_id)})

    cursor = after
    last_heard = time.monotonic()

    while True:
        try:
            messages = board.read(job_id, cursor, heartbeat)
        except BoardUnavailableError:
            # The client's reconnect, with its Last-Event-ID, is the retry.
            yield _sse("failed", {"reason": "Lost track of the scan. Reload to check on it."})
            return

        if not messages:
            if time.monotonic() - last_heard >= stall:
                yield _sse(
                    "failed",
                    {"reason": "The scan stopped responding. Open it to try again."},
                )
                return
            # A comment line. Clients ignore it; proxies see traffic.
            yield ": still working\n\n"
            continue

        last_heard = time.monotonic()
        for message in messages:
            cursor = message.id
            yield _sse(message.event, message.data, message.id)
            if message.is_final:
                return


def _sse(event: str, data: dict[str, object], event_id: str | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data)}\n\n"
