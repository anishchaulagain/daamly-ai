"""Turning a job's messages into server-sent events."""

from __future__ import annotations

import uuid

from bhau.api.progress import stream
from bhau.jobs.board import BoardUnavailableError, MemoryJobBoard, Message

USER = uuid.uuid4()


class TestStream:
    def test_quiet_stretches_send_heartbeats(self) -> None:
        board = MemoryJobBoard()
        job = board.create(USER)
        events = stream(board, job, heartbeat=0.01)

        assert next(events).startswith("event: open")
        assert next(events) == ": still working\n\n"

    def test_a_job_that_goes_silent_is_given_up_on(self) -> None:
        """A worker killed mid-scan cannot say so. Without a limit the page
        would show a spinner until the user gave up on it."""
        board = MemoryJobBoard()
        job = board.create(USER)

        body = "".join(stream(board, job, heartbeat=0.01, stall=0.05))

        assert "event: failed" in body
        assert "stopped responding" in body

    def test_losing_the_board_ends_the_stream_with_a_reason(self) -> None:
        class DownBoard(MemoryJobBoard):
            def read(self, job_id: uuid.UUID, after: str | None, timeout: float) -> list[Message]:
                raise BoardUnavailableError("redis is down")

        body = "".join(stream(DownBoard(), uuid.uuid4()))

        assert "event: failed" in body
        assert "Reload" in body

    def test_a_resumed_stream_does_not_open_again(self) -> None:
        board = MemoryJobBoard()
        job = board.create(USER)
        board.finish(job, error="stopped")

        body = "".join(stream(board, job, after="0"))

        assert "event: open" not in body
        assert "event: failed" in body
