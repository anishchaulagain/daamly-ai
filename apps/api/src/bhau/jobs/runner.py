"""Running a scan somewhere other than the request that asked for it.

A scan takes the better part of a minute, so the request that starts one
answers straight away and the scan runs elsewhere:

* ``ThreadRunner`` runs it on a thread in the API process. Nothing else has
  to be running, which is what local development and a single small server
  want. A restart loses the scans in flight.
* ``CeleryRunner`` hands it to the Celery worker (``bhau.jobs.worker``)
  through Redis. The API stays responsive however many scans are running, a
  restart of the API loses nothing, and the worker can run on another
  machine.

Either way the same two functions do the work: ``perform`` runs the pipeline
and ``execute`` turns whatever happened into the job's last message.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from bhau.core.quota import QuotaExceededError
from bhau.core.storage import BlobStore, upload_key
from bhau.ingest.stage import UnsupportedUploadError
from bhau.scan.pipeline import ScanPipeline, ScanReport, StageEvent

from .board import JobBoard

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ScanJob:
    """What to scan, in a form that survives being queued."""

    job_id: UUID
    user_id: UUID
    filename: str | None = None
    retry_of: UUID | None = None
    """A failed scan to resume rather than a new one to start."""

    def to_message(self, storage_key: str) -> dict[str, str | None]:
        """Plain strings, because the queue carries JSON. Pickle would carry
        anything -- including code, from anyone who can write to Redis."""
        return {
            "job_id": str(self.job_id),
            "user_id": str(self.user_id),
            "filename": self.filename,
            "retry_of": str(self.retry_of) if self.retry_of else None,
            "storage_key": storage_key,
        }

    @classmethod
    def from_message(cls, message: dict[str, str | None]) -> tuple[ScanJob, str]:
        """The job and where its upload is stored."""
        retry_of = message.get("retry_of")
        return (
            cls(
                job_id=UUID(str(message["job_id"])),
                user_id=UUID(str(message["user_id"])),
                filename=message.get("filename"),
                retry_of=UUID(retry_of) if retry_of else None,
            ),
            str(message["storage_key"]),
        )


class ScanRunner(Protocol):
    def submit(self, job: ScanJob, data: bytes) -> None:
        """Start the scan. Returns once it is under way, not once it is done."""
        ...


def perform(pipeline: ScanPipeline, board: JobBoard, job: ScanJob, data: bytes) -> ScanReport:
    """Run the scan, publishing each step to the board as it finishes."""

    def publish(event: StageEvent) -> None:
        board.publish(job.job_id, event)

    if job.retry_of is not None:
        return pipeline.resume(job.user_id, job.retry_of, data, on_progress=publish)
    return pipeline.run(job.user_id, data, job.filename, on_progress=publish)


def execute(board: JobBoard, job: ScanJob, work: Callable[[], ScanReport]) -> None:
    """Run ``work`` and close the job with whatever happened.

    Nothing escapes. Whatever runs this -- a thread, a worker -- has nowhere
    useful to raise to, and losing the reason would leave the browser
    watching a stream that simply stops.
    """
    try:
        report = work()
    except QuotaExceededError as exhausted:
        board.finish(job.job_id, error=str(exhausted))
    except UnsupportedUploadError:
        board.finish(job.job_id, error="That file is not a readable image or PDF")
    except Exception as failure:
        logger.exception("scan job %s failed", job.job_id)
        board.finish(job.job_id, error=f"The scan failed: {failure}")
    else:
        board.finish(job.job_id, report=report)


class ThreadRunner:
    """Runs each scan on its own thread in this process."""

    def __init__(self, pipeline: ScanPipeline, board: JobBoard) -> None:
        self._pipeline = pipeline
        self._board = board

    def submit(self, job: ScanJob, data: bytes) -> None:
        threading.Thread(
            target=execute,
            args=(self._board, job, lambda: perform(self._pipeline, self._board, job, data)),
            name=f"scan-{job.job_id}",
            daemon=True,
        ).start()


class CeleryRunner:
    """Queues each scan for the Celery worker.

    The upload goes to storage first and the queued message carries its key.
    Fifteen megabytes of photo do not belong in a queue, and the worker may
    be on another machine, so storage is the one place both can read. It is
    the same key the pipeline keeps the original under, so this is not a
    second copy: the pipeline rewrites it with its real type once ingest has
    read the file, and for a retry it is already there and is not written
    at all.
    """

    def __init__(self, store: BlobStore, send: Callable[[dict[str, str | None]], None]) -> None:
        self._store = store
        self._send = send

    def submit(self, job: ScanJob, data: bytes) -> None:
        key = upload_key(job.user_id, hashlib.sha256(data).hexdigest())
        if not self._store.exists(key):
            self._store.put(key, data, "application/octet-stream")
        self._send(job.to_message(key))
