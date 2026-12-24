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

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect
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
    """Create every table straight from the models.

    For the in-memory test databases, where running every migration on every
    test would cost time and prove nothing new: a test asserts separately
    that the migrations build exactly this schema. Real databases use
    :func:`migrate`.
    """
    Base.metadata.create_all(engine)


# The first revision: the schema as create_all built it before migrations.
BASELINE_REVISION = "0001"

# Any table the baseline created. Its presence without Alembic's own table
# means a database made by create_all, from before migrations.
_BASELINE_TABLE = "users"


def migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", "bhau:migrations")
    return config


def migrate(engine: Engine) -> None:
    """Bring the database to the latest revision.

    A database created by ``create_all`` before migrations existed already
    has the baseline schema but no record of it, so it is stamped at the
    baseline rather than migrated: creating its tables again would fail.
    Later revisions then apply to it like any other.
    """
    config = migration_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        tables = set(inspect(connection).get_table_names())

        if "alembic_version" not in tables and _BASELINE_TABLE in tables:
            logger.info("database predates migrations; recording it at the baseline")
            command.stamp(config, BASELINE_REVISION)

        command.upgrade(config, "head")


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
