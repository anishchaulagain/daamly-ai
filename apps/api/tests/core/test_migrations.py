"""The migrations build the schema the models describe.

The rest of the suite creates tables straight from the models, which is fast
and says nothing about the migrations. This file is what does: a model change
without a revision fails here rather than on the first deploy.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from bhau.core.db import BASELINE_REVISION, create_all, migrate, migration_config
from bhau.core.models import Base, User
from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.orm import Session

# Set in CI, which runs a Postgres service: production runs Postgres, and
# JSONB and timezone-aware columns are where SQLite would hide a difference.
POSTGRES_URL = os.environ.get("BHAU_TEST_POSTGRES_URL")


@pytest.fixture(params=["sqlite", "postgres"])
def engine(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Engine]:
    if request.param == "postgres":
        if not POSTGRES_URL:
            pytest.skip("BHAU_TEST_POSTGRES_URL is not set")
        built = create_engine(POSTGRES_URL)
        # Each test starts from an empty database.
        with built.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    else:
        # A file, not memory: Alembic and the test each open connections,
        # and they must see one database.
        built = create_engine(f"sqlite:///{tmp_path / 'migrations.db'}")

    yield built
    built.dispose()


def head() -> str:
    revision = ScriptDirectory.from_config(migration_config()).get_current_head()
    assert revision is not None
    return revision


def current(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def test_the_migrations_build_exactly_the_models_schema(engine: Engine) -> None:
    migrate(engine)

    with engine.connect() as connection:
        drift = compare_metadata(MigrationContext.configure(connection), Base.metadata)

    assert drift == [], (
        "The models and the migrations disagree. Add a revision: "
        'npm run db:revision -- --rev-id <next> -m "what changed"'
    )


def test_a_new_database_ends_at_the_latest_revision(engine: Engine) -> None:
    migrate(engine)
    assert current(engine) == head()


def test_migrating_twice_changes_nothing(engine: Engine) -> None:
    migrate(engine)
    migrate(engine)
    assert current(engine) == head()


def test_a_database_from_before_migrations_is_stamped_not_rebuilt(engine: Engine) -> None:
    create_all(engine)
    with Session(engine) as session:
        session.add(User(id=uuid.uuid4(), email="sita@example.com"))
        session.commit()

    migrate(engine)

    assert current(engine) == head()
    with Session(engine) as session:
        assert session.scalars(select(User.email)).all() == ["sita@example.com"]


def test_an_empty_database_is_migrated_rather_than_stamped(engine: Engine) -> None:
    """Stamping is only for databases that already have the tables; an empty
    one stamped would be recorded as migrated while having no tables."""
    migrate(engine)
    assert "users" in inspect(engine).get_table_names()


def test_every_revision_can_be_undone(engine: Engine) -> None:
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        command.downgrade(config, "base")

    tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
    assert tables == set()


def test_the_baseline_is_the_first_revision() -> None:
    script = ScriptDirectory.from_config(migration_config())
    assert [rev.revision for rev in script.walk_revisions()][-1] == BASELINE_REVISION


def test_stamping_records_the_baseline_only(engine: Engine) -> None:
    """A database stamped at the baseline still runs every later revision."""
    create_all(engine)
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.stamp(config, BASELINE_REVISION)

    with engine.connect() as connection:
        version = connection.execute(text("select version_num from alembic_version")).scalar()
    assert version == BASELINE_REVISION
