"""Database fixtures, shared by every suite that persists anything.

Every test using these runs against in-memory SQLite. That is a deliberate trade:
these tests run on every save, and a suite that needs a Postgres container
running is a suite that gets skipped. The models use dialect-neutral column
types precisely so this works -- ``JSONB`` on Postgres, plain JSON here.

What it costs: nothing here exercises Postgres-specific behaviour. Anything
that comes to depend on JSONB operators, ``ON CONFLICT`` or pgvector needs an
integration test against the real thing, marked ``integration`` so it stays
opt-in.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from bhau.core.db import create_all, create_session_factory
from bhau.core.models import User
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def engine() -> Iterator[Engine]:
    # StaticPool keeps every connection pointed at the same in-memory
    # database. Without it each connection gets its own blank one, and a row
    # written in a fixture is invisible to the test that asked for it.
    built = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    create_all(built)
    yield built
    built.dispose()


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


@pytest.fixture
def alice(factory: sessionmaker[Session]) -> uuid.UUID:
    return _make_user(factory, "alice@example.com")


@pytest.fixture
def bob(factory: sessionmaker[Session]) -> uuid.UUID:
    return _make_user(factory, "bob@example.com")


def _make_user(factory: sessionmaker[Session], email: str) -> uuid.UUID:
    user = User(id=uuid.uuid4(), email=email)
    with factory() as session:
        session.add(user)
        session.commit()
    return user.id
