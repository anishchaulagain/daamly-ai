"""Both job boards keep a job's progress in order, readable from any point."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta

import fakeredis
import pytest
from bhau.core.models import ScanStatus, Stage, StageStatus
from bhau.core.settings import Settings
from bhau.jobs import build_job_board
from bhau.jobs.board import (
    MAX_MESSAGES,
    BoardUnavailableError,
    JobBoard,
    MemoryJobBoard,
    RedisJobBoard,
)
from bhau.scan.pipeline import ScanReport, StageEvent
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

USER = uuid.uuid4()
OTHER = uuid.uuid4()


def unreachable() -> Redis:
    """A real client pointed at a port nothing listens on."""
    return Redis(
        port=1, socket_connect_timeout=0.2, retry=Retry(NoBackoff(), 0), decode_responses=True
    )


def step(detail: str) -> StageEvent:
    return StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, detail)


@pytest.fixture(params=["memory", "redis"])
def board(request: pytest.FixtureRequest) -> Iterator[JobBoard]:
    if request.param == "memory":
        yield MemoryJobBoard()
    else:
        yield RedisJobBoard(fakeredis.FakeRedis(decode_responses=True))


class TestOwnership:
    def test_a_job_belongs_to_whoever_started_it(self, board: JobBoard) -> None:
        job = board.create(USER)
        assert board.owns(job, USER)
        assert not board.owns(job, OTHER)

    def test_an_unknown_job_belongs_to_nobody(self, board: JobBoard) -> None:
        assert not board.owns(uuid.uuid4(), USER)


class TestRunningCount:
    def test_counts_unfinished_jobs_per_user(self, board: JobBoard) -> None:
        first = board.create(USER)
        board.create(USER)
        board.create(OTHER)

        assert board.running_for(USER) == 2

        board.finish(first, error="stopped")
        assert board.running_for(USER) == 1

    def test_a_job_that_never_finishes_ages_out(self) -> None:
        """A worker killed mid-scan cannot close its job. Without an age
        limit the user would be one scan slot short for good."""
        for board in (
            MemoryJobBoard(max_runtime=timedelta(0)),
            RedisJobBoard(fakeredis.FakeRedis(decode_responses=True), max_runtime=timedelta(0)),
        ):
            board.create(USER)
            time.sleep(0.01)
            assert board.running_for(USER) == 0


class TestReading:
    def test_messages_come_back_in_order_ending_with_the_result(self, board: JobBoard) -> None:
        job = board.create(USER)
        scan_id = uuid.uuid4()
        board.publish(job, step("Prepared the image"))
        board.publish(job, step("Identified it"))
        board.finish(job, report=ScanReport(scan_id=scan_id, status=ScanStatus.COMPLETE))

        messages = board.read(job, None, 0.1)

        assert [m.event for m in messages] == ["stage", "stage", "done"]
        assert messages[0].data["detail"] == "Prepared the image"
        assert messages[-1].data["scan"] == str(scan_id)
        assert messages[-1].is_final

    def test_reading_after_an_id_returns_only_what_came_later(self, board: JobBoard) -> None:
        """What lets a reconnecting browser pick up where it left off."""
        job = board.create(USER)
        board.publish(job, step("one"))
        board.publish(job, step("two"))
        seen = board.read(job, None, 0.1)[0]

        board.publish(job, step("three"))
        rest = board.read(job, seen.id, 0.1)

        assert [m.data["detail"] for m in rest] == ["two", "three"]

    def test_a_failure_is_the_last_message(self, board: JobBoard) -> None:
        job = board.create(USER)
        board.finish(job, error="Daily limit reached")

        (message,) = board.read(job, None, 0.1)
        assert message.event == "failed"
        assert message.data == {"reason": "Daily limit reached"}

    def test_a_job_without_a_result_still_ends(self, board: JobBoard) -> None:
        job = board.create(USER)
        board.finish(job)
        assert board.read(job, None, 0.1)[0].event == "failed"

    def test_waiting_returns_empty_when_nothing_arrives(self, board: JobBoard) -> None:
        job = board.create(USER)
        started = time.monotonic()

        assert board.read(job, None, 0.2) == []
        assert time.monotonic() - started < 2

    def test_a_waiting_reader_wakes_when_a_message_arrives(self, board: JobBoard) -> None:
        job = board.create(USER)
        threading.Timer(0.1, lambda: board.publish(job, step("late"))).start()

        started = time.monotonic()
        messages = board.read(job, None, 5)

        assert [m.data["detail"] for m in messages] == ["late"]
        assert time.monotonic() - started < 4

    def test_a_flood_of_progress_never_crowds_out_the_result(self, board: JobBoard) -> None:
        job = board.create(USER)
        for n in range(MAX_MESSAGES * 2):
            board.publish(job, step(str(n)))
        board.finish(job, error="stopped")

        messages = board.read(job, None, 0.1)
        assert messages[-1].event == "failed"
        assert len(messages) <= MAX_MESSAGES


class TestMemoryBoard:
    def test_finished_jobs_are_swept(self) -> None:
        board = MemoryJobBoard(retention=timedelta(0))
        job = board.create(USER)
        board.finish(job, error="stopped")
        time.sleep(0.01)

        board.create(USER)  # sweeps

        assert not board.owns(job, USER)

    def test_nothing_is_added_after_the_result(self) -> None:
        board = MemoryJobBoard()
        job = board.create(USER)
        board.finish(job, error="stopped")
        board.publish(job, step("too late"))

        assert len(board.read(job, None, 0.1)) == 1


class TestRedisBoard:
    def test_two_api_processes_see_the_same_job(self) -> None:
        """The point of it: the worker publishes, and whichever API process
        the browser reaches can stream it."""
        server = fakeredis.FakeServer()
        worker, api = (
            RedisJobBoard(fakeredis.FakeRedis(server=server, decode_responses=True))
            for _ in range(2)
        )

        job = api.create(USER)
        worker.publish(job, step("from the worker"))
        worker.finish(job, error="stopped")

        assert api.owns(job, USER)
        assert [m.event for m in api.read(job, None, 0.1)] == ["stage", "failed"]
        assert api.running_for(USER) == 0

    def test_finished_jobs_expire(self) -> None:
        client = fakeredis.FakeRedis(decode_responses=True)
        board = RedisJobBoard(client, retention=timedelta(minutes=10))
        job = board.create(USER)
        board.finish(job, error="stopped")

        assert 0 < client.ttl(f"bhau:jobs:{job}") <= 600
        assert 0 < client.ttl(f"bhau:jobs:{job}:events") <= 600

    def test_an_unreachable_redis_is_reported_not_raised_raw(self) -> None:
        board = RedisJobBoard(unreachable())
        job = uuid.uuid4()

        with pytest.raises(BoardUnavailableError):
            board.create(USER)
        with pytest.raises(BoardUnavailableError):
            board.running_for(USER)
        with pytest.raises(BoardUnavailableError):
            board.read(job, None, 0.1)

    def test_publishing_into_an_unreachable_redis_does_not_fail_the_scan(self) -> None:
        board = RedisJobBoard(unreachable())
        job = uuid.uuid4()

        board.publish(job, step("lost"))
        board.finish(job, error="stopped")


class TestBuilding:
    def test_memory_without_redis(self) -> None:
        assert isinstance(build_job_board(Settings(database_url="sqlite://")), MemoryJobBoard)

    def test_redis_when_configured(self) -> None:
        settings = Settings(database_url="sqlite://", redis_url="redis://localhost:6379/0")
        assert isinstance(build_job_board(settings), RedisJobBoard)
