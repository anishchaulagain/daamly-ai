"""Engine and session construction.

Sync SQLAlchemy rather than async, deliberately. Celery is synchronous, the
pipeline's own clients are synchronous (``httpx.Client``, PaddleOCR,
``curl_cffi``), and the work this service does is dominated by waiting on
scrapers and models rather than by connection concurrency. One mental model
across the API and the worker is worth more here than the throughput an async
driver would add to a workload that spends most of its time in a subprocess.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

logger = logging.getLogger(__name__)

DEFAULT_URL = "postgresql+psycopg://bhau:bhau@localhost:5432/bhau"


def create_db_engine(url: str = DEFAULT_URL, *, echo: bool = False) -> Engine:
    """Build an engine for a database URL.

    ``pool_pre_ping`` is on because scans are long: a worker can hold a
    connection across a Playwright fetch and come back to find the database
    closed it. Without the ping that surfaces as a failed scan rather than a
    reconnect.
    """
    engine = create_engine(url, echo=echo, pool_pre_ping=True, future=True)
    logger.info("database engine created for %s", engine.url.render_as_string(hide_password=True))
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """A session factory for an engine.

    ``expire_on_commit`` is off. A scan writes a stage result and then reports
    it over SSE; with expiry on, reading any attribute after the commit issues
    a fresh SELECT, which on a scoped session is a second round trip to
    re-fetch a row we just wrote.
    """
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def create_all(engine: Engine) -> None:
    """Create every table.

    For tests and local bring-up only. Schema changes against a real database
    want migrations, which arrive with the Postgres container -- there is no
    deployed schema to migrate yet, and an Alembic tree that has never been
    run against a database is scaffolding rather than a migration history.
    """
    Base.metadata.create_all(engine)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """An unscoped transactional session.

    Prefer :func:`bhau.core.scoping.owned_session` for anything serving a
    request. This exists for setup, tests and work that is nobody's.
    """
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
