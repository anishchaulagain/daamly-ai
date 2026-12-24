"""Running a scan on a thread or on the worker, and closing its job either way."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from bhau.core.models import ScanStatus, Stage, StageStatus
from bhau.core.quota import QuotaExceededError
from bhau.core.settings import Settings
from bhau.core.storage import LocalBlobStore, StorageError, upload_key
from bhau.ingest.stage import UnsupportedUploadError
from bhau.jobs import build_runner
from bhau.jobs.board import MemoryJobBoard
from bhau.jobs.runner import CeleryRunner, ScanJob, ThreadRunner, execute, perform
from bhau.jobs.tasks import WorkerContext, handle, make_celery
from bhau.scan.pipeline import ScanPipeline, ScanReport, StageEvent

from ..api.conftest import FakePipeline

USER = uuid.uuid4()
DATA = b"\xff\xd8 a photo"


def started(board: MemoryJobBoard, retry_of: uuid.UUID | None = None) -> ScanJob:
    return ScanJob(job_id=board.create(USER), user_id=USER, filename="p.jpg", retry_of=retry_of)


def outcome(board: MemoryJobBoard, job: ScanJob) -> dict[str, object]:
    return board.read(job.job_id, None, 5)[-1].data


@pytest.fixture
def board() -> MemoryJobBoard:
    return MemoryJobBoard()


@pytest.fixture
def pipeline() -> FakePipeline:
    return FakePipeline()


@pytest.fixture
def store(tmp_path: Path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path / "uploads")


class TestMessages:
    def test_a_job_survives_the_queue(self) -> None:
        job = ScanJob(uuid.uuid4(), USER, filename="q.pdf", retry_of=uuid.uuid4())

        message = json.loads(json.dumps(job.to_message("uploads/x/y")))

        assert ScanJob.from_message(message) == (job, "uploads/x/y")

    def test_a_new_scan_has_nothing_to_retry(self) -> None:
        job = ScanJob(uuid.uuid4(), USER)
        assert ScanJob.from_message(job.to_message("k"))[0].retry_of is None


class TestExecute:
    def test_progress_and_the_result_reach_the_board(
        self, board: MemoryJobBoard, pipeline: FakePipeline
    ) -> None:
        scan_id = uuid.uuid4()
        pipeline.events = [StageEvent(Stage.INGEST, StageStatus.SUCCEEDED, "Prepared")]
        pipeline.report = ScanReport(scan_id=scan_id, status=ScanStatus.COMPLETE)
        job = started(board)

        execute(board, job, lambda: perform(as_pipeline(pipeline), board, job, DATA))

        messages = board.read(job.job_id, None, 1)
        assert [m.event for m in messages] == ["stage", "done"]
        assert messages[-1].data["scan"] == str(scan_id)
        assert pipeline.calls == [(USER, len(DATA))]

    def test_a_retry_resumes_the_scan(self, board: MemoryJobBoard, pipeline: FakePipeline) -> None:
        failed = uuid.uuid4()
        job = started(board, retry_of=failed)

        execute(board, job, lambda: perform(as_pipeline(pipeline), board, job, DATA))

        assert pipeline.resumed == [(USER, failed, DATA)]
        assert pipeline.calls == []

    @pytest.mark.parametrize(
        ("raised", "reason"),
        [
            (QuotaExceededError(50, 50, datetime.now(UTC)), "Daily limit reached"),
            (UnsupportedUploadError("no"), "not a readable image or PDF"),
            (RuntimeError("searxng is down"), "The scan failed: searxng is down"),
        ],
    )
    def test_a_failure_becomes_the_reason(
        self, board: MemoryJobBoard, raised: Exception, reason: str
    ) -> None:
        job = started(board)

        def fail() -> ScanReport:
            raise raised

        execute(board, job, fail)

        assert reason in str(outcome(board, job)["reason"])


class TestThreadRunner:
    def test_runs_the_scan_in_the_background(
        self, board: MemoryJobBoard, pipeline: FakePipeline
    ) -> None:
        job = started(board)

        ThreadRunner(as_pipeline(pipeline), board).submit(job, DATA)

        assert board.read(job.job_id, None, 5)[-1].event == "done"


class TestCeleryRunner:
    def test_the_upload_goes_to_storage_and_its_key_to_the_queue(
        self, board: MemoryJobBoard, store: LocalBlobStore
    ) -> None:
        sent: list[dict[str, str | None]] = []
        job = started(board)

        CeleryRunner(store, sent.append).submit(job, DATA)

        key = upload_key(USER, hashlib.sha256(DATA).hexdigest())
        assert sent == [job.to_message(key)]
        assert store.get(key) == DATA

    def test_a_kept_original_is_not_written_again(
        self, board: MemoryJobBoard, tmp_path: Path
    ) -> None:
        class CountingStore(LocalBlobStore):
            writes = 0

            def put(self, key: str, data: bytes, content_type: str) -> None:
                CountingStore.writes += 1
                super().put(key, data, content_type)

        store = CountingStore(tmp_path / "uploads")
        runner = CeleryRunner(store, lambda message: None)

        runner.submit(started(board), DATA)
        runner.submit(started(board, retry_of=uuid.uuid4()), DATA)

        assert CountingStore.writes == 1


class TestWorkerTask:
    def test_runs_a_queued_scan_from_storage(
        self, board: MemoryJobBoard, pipeline: FakePipeline, store: LocalBlobStore
    ) -> None:
        job = started(board)
        store.put("uploads/k", DATA, "image/jpeg")

        handle(WorkerContext(as_pipeline(pipeline), board, store), job.to_message("uploads/k"))

        assert pipeline.calls == [(USER, len(DATA))]
        assert board.read(job.job_id, None, 1)[-1].event == "done"

    def test_a_missing_upload_ends_the_job_with_a_reason(
        self, board: MemoryJobBoard, pipeline: FakePipeline, store: LocalBlobStore
    ) -> None:
        job = started(board)

        handle(WorkerContext(as_pipeline(pipeline), board, store), job.to_message("uploads/gone"))

        assert "Upload it again" in str(outcome(board, job)["reason"])
        assert pipeline.calls == []

    def test_unreadable_storage_ends_the_job_with_a_reason(
        self, board: MemoryJobBoard, pipeline: FakePipeline, tmp_path: Path
    ) -> None:
        class BrokenStore(LocalBlobStore):
            def get(self, key: str) -> bytes:
                raise StorageError("minio is down")

        job = started(board)
        broken = BrokenStore(tmp_path)

        handle(WorkerContext(as_pipeline(pipeline), board, broken), job.to_message("uploads/k"))

        assert "Try again shortly" in str(outcome(board, job)["reason"])

    def test_messages_are_json_only(self) -> None:
        """Pickle would run whatever anyone able to write to Redis put in a
        message."""
        celery = make_celery(Settings(database_url="sqlite://", redis_url="redis://x:6379/0"))
        assert celery.conf.accept_content == ["json"]
        assert celery.conf.task_serializer == "json"


class TestBuildingARunner:
    def test_a_thread_unless_the_worker_is_on(
        self, board: MemoryJobBoard, pipeline: FakePipeline, store: LocalBlobStore
    ) -> None:
        runner = build_runner(
            Settings(database_url="sqlite://"), as_pipeline(pipeline), board, store
        )
        assert isinstance(runner, ThreadRunner)

    def test_the_worker_when_switched_on(
        self, board: MemoryJobBoard, pipeline: FakePipeline, store: LocalBlobStore
    ) -> None:
        settings = Settings(
            database_url="sqlite://", redis_url="redis://localhost:6379/0", scan_worker=True
        )
        assert isinstance(build_runner(settings, as_pipeline(pipeline), board, store), CeleryRunner)


class TestSettings:
    def test_the_worker_needs_redis(self) -> None:
        with pytest.raises(ValueError, match="BHAU_REDIS_URL"):
            Settings(database_url="sqlite://", scan_worker=True)

    def test_the_worker_needs_storage(self) -> None:
        with pytest.raises(ValueError, match="BHAU_STORAGE_BACKEND"):
            Settings(
                database_url="sqlite://",
                scan_worker=True,
                redis_url="redis://localhost:6379/0",
                storage_backend="",
            )


def as_pipeline(fake: FakePipeline) -> ScanPipeline:
    return fake  # type: ignore[return-value]
