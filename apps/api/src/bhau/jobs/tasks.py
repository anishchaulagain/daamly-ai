"""What the worker does with a queued scan.

Kept apart from ``worker``, which builds the Celery app from the process's
settings as it is imported: everything here can be imported, and tested,
without a configured environment.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from celery import Celery

from bhau.core.settings import Settings
from bhau.core.storage import BlobNotFoundError, BlobStore, StorageError
from bhau.scan.pipeline import ScanPipeline

from .board import MAX_RUNTIME, JobBoard
from .runner import ScanJob, execute, perform

logger = logging.getLogger(__name__)

TASK = "bhau.scan"
QUEUE = "scans"


def make_celery(settings: Settings) -> Celery:
    """A Celery app for the queue in ``settings.redis_url``.

    The API uses one only to send; the worker uses the same configuration to
    receive, which is why both build it here.
    """
    app = Celery("bhau", broker=settings.redis_url)
    app.conf.update(
        # JSON only. Pickle would run whatever anyone able to write to Redis
        # put in a message.
        task_serializer="json",
        accept_content=["json"],
        # Results go to the job board, where the browser reads them, not to
        # a Celery result backend nobody reads.
        task_ignore_result=True,
        task_default_queue=QUEUE,
        # One scan at a time per worker slot. A scan is long, so a slot that
        # prefetched a second would hold it back while a free slot elsewhere
        # sat idle.
        worker_prefetch_multiplier=1,
        # Acknowledged on receipt, so a worker that dies mid-scan does not
        # get the scan redelivered and spend the user's allowance twice. The
        # scan shows as failed and can be retried from what it kept.
        task_acks_late=False,
        task_time_limit=int(MAX_RUNTIME.total_seconds()),
        broker_connection_retry_on_startup=True,
        worker_hijack_root_logger=False,
    )
    return app


@dataclass(frozen=True, slots=True)
class WorkerContext:
    """What every scan on this worker shares, built once per process."""

    pipeline: ScanPipeline
    board: JobBoard
    store: BlobStore


def handle(context: WorkerContext, message: dict[str, str | None]) -> None:
    """Run one queued scan to its end, reporting to the board throughout.

    Never raises: the outcome, good or bad, is the job's last message.
    """
    job, key = ScanJob.from_message(message)
    logger.info("scan job %s starting", job.job_id)

    try:
        data = context.store.get(key)
    except BlobNotFoundError:
        context.board.finish(
            job.job_id, error="The upload was not found in storage. Upload it again."
        )
        return
    except StorageError as exc:
        logger.warning("could not read the upload for job %s: %s", job.job_id, exc)
        context.board.finish(
            job.job_id, error="The upload could not be read from storage. Try again shortly."
        )
        return

    execute(context.board, job, lambda: perform(context.pipeline, context.board, job, data))
    logger.info("scan job %s finished", job.job_id)
