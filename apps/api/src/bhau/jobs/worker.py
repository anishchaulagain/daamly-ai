"""The Celery worker that runs scans.

Started with ``npm run worker``, which runs::

    celery -A bhau.jobs.worker worker --pool threads

Threads rather than Celery's default of forked processes: a scan spends most
of its time waiting on a model or a store's website, the pipeline is already
run from several threads at once by the API, and forking does not exist on
Windows. ``--concurrency`` sets how many scans run at once.

The pipeline, the job board and storage are built on the first scan, not at
import, so the worker starts in a second and a scan that never comes costs
nothing.
"""

from __future__ import annotations

import threading

from bhau.core.db import create_db_engine, create_session_factory
from bhau.core.settings import get_settings
from bhau.core.storage import build_blob_store
from bhau.observe.logs import configure_logging
from bhau.observe.tracing import configure_tracing
from bhau.scan.wiring import build_pipeline

from . import build_job_board
from .tasks import TASK, WorkerContext, handle, make_celery

settings = get_settings()
configure_logging(settings.log_format)
configure_tracing()

app = make_celery(settings)

_context: WorkerContext | None = None
_building = threading.Lock()


def context() -> WorkerContext:
    """This process's pipeline, board and storage, built once."""
    global _context
    with _building:
        if _context is None:
            store = build_blob_store(settings)
            if store is None:
                raise RuntimeError("The scan worker needs BHAU_STORAGE_BACKEND set")

            sessions = create_session_factory(create_db_engine(settings.database_url))
            _context = WorkerContext(
                pipeline=build_pipeline(settings, sessions, store=store),
                board=build_job_board(settings),
                store=store,
            )
        return _context


# Celery ships no types, so its decorator is untyped; the function is not.
@app.task(name=TASK)  # type: ignore[untyped-decorator]
def run_scan(message: dict[str, str | None]) -> None:
    handle(context(), message)
