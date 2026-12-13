"""Seam: owned_session().

What this catches: whether one user can reach another user's data. The plan
puts this at the repository layer rather than per-route for a specific reason
-- a per-route filter works perfectly until somebody adds a route and forgets,
and nothing about that day looks different from any other.

So the tests are written as that forgetful developer. They issue the queries
somebody would write without thinking about ownership at all: a bare
``select(Scan)``, a ``get()`` by primary key, a count, a relationship load, a
join. Each one has to come back empty or scoped without the query having asked
for it.

What this misses: raw SQL and Core-level execution, which are outside the ORM
hook by construction and documented as such; and whether the right user id
reaches the session in the first place, which is authentication's job.
"""

from __future__ import annotations

import uuid

import pytest
from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus, Upload
from bhau.core.scoping import (
    OwnershipError,
    owned_session,
    owner_of,
    unscoped,
    unscoped_session,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker


def upload(**overrides: object) -> Upload:
    base: dict[str, object] = {
        "sha256": "a" * 64,
        "mime_type": "image/jpeg",
        "byte_size": 1024,
        "storage_key": "uploads/one.jpg",
    }
    base.update(overrides)
    return Upload(**base)


def seed_scan(
    factory: sessionmaker[Session],
    user_id: uuid.UUID,
    *,
    sha256: str = "a" * 64,
) -> uuid.UUID:
    """One upload, one scan, one stage result, all owned by ``user_id``."""
    with owned_session(factory, user_id) as session:
        stored = upload(sha256=sha256)
        session.add(stored)
        session.flush()

        scan = Scan(upload_id=stored.id, status=ScanStatus.COMPLETE)
        session.add(scan)
        session.flush()

        session.add(
            StageResult(
                scan_id=scan.id,
                stage=Stage.VISION,
                status=StageStatus.SUCCEEDED,
                payload={"brand": "Dell"},
            )
        )
        return scan.id


class TestReadIsolation:
    """Written as the developer who forgot. None of these queries mentions
    ownership."""

    def test_a_bare_select_returns_only_your_own(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        seed_scan(factory, alice)
        seed_scan(factory, bob)

        with owned_session(factory, alice) as session:
            found = session.execute(select(Scan)).scalars().all()

        assert len(found) == 1
        assert found[0].user_id == alice

    def test_get_by_primary_key_cannot_fetch_someone_elses_row(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """The most natural way to write the leak: the id came from a URL and
        looks like a perfectly ordinary lookup."""
        bobs_scan = seed_scan(factory, bob)

        with owned_session(factory, alice) as session:
            # get() consults the identity map first, so the filter has to
            # apply to the SELECT it falls back to.
            found = session.execute(select(Scan).where(Scan.id == bobs_scan)).scalar_one_or_none()

        assert found is None

    def test_a_count_does_not_count_other_users(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """An unfiltered count leaks less than rows do, and still tells you
        how many scans somebody else ran."""
        seed_scan(factory, alice)
        seed_scan(factory, bob, sha256="b" * 64)
        seed_scan(factory, bob, sha256="c" * 64)

        with owned_session(factory, alice) as session:
            total = session.execute(select(func.count()).select_from(Scan)).scalar_one()

        assert total == 1

    def test_a_relationship_load_is_scoped_too(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """Nobody writes a WHERE clause for a relationship load, so the filter
        has to reach loader options rather than only top-level statements."""
        seed_scan(factory, alice)
        seed_scan(factory, bob)

        with owned_session(factory, bob) as session:
            scan = session.execute(select(Scan)).scalars().one()
            stages = scan.stages

        assert stages
        assert all(stage.user_id == bob for stage in stages)

    def test_a_join_through_another_table_stays_scoped(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        seed_scan(factory, alice)
        seed_scan(factory, bob)

        with owned_session(factory, alice) as session:
            rows = (
                session.execute(select(StageResult).join(Scan, StageResult.scan_id == Scan.id))
                .scalars()
                .all()
            )

        assert len(rows) == 1
        assert rows[0].user_id == alice

    def test_child_tables_are_scoped_without_joining_the_parent(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """This is what the denormalised user_id buys. Querying stage results
        directly, with no mention of scans, is still scoped -- a normalised
        schema would need the join to be remembered."""
        seed_scan(factory, alice)
        seed_scan(factory, bob)

        with owned_session(factory, bob) as session:
            rows = session.execute(select(StageResult)).scalars().all()

        assert len(rows) == 1
        assert rows[0].user_id == bob

    def test_an_empty_database_is_not_an_error(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            assert session.execute(select(Scan)).scalars().all() == []


class TestWriteOwnership:
    def test_new_rows_are_stamped_with_the_session_owner(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Nothing downstream has to remember to set user_id, which is the
        point: the thing nobody remembers is the thing that leaks."""
        with owned_session(factory, alice) as session:
            stored = upload()
            session.add(stored)

        with owned_session(factory, alice) as session:
            assert session.execute(select(Upload)).scalars().one().user_id == alice

    def test_writing_a_row_owned_by_someone_else_is_refused(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """Otherwise a session can write a row it cannot then read: data that
        exists, belongs to a user who never created it, and is invisible to
        the one who did."""
        with pytest.raises(OwnershipError), owned_session(factory, alice) as session:
            session.add(upload(user_id=bob))

    def test_a_write_is_rolled_back_when_the_block_raises(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with pytest.raises(RuntimeError), owned_session(factory, alice) as session:
            session.add(upload())
            session.flush()
            raise RuntimeError("something went wrong mid-scan")

        with owned_session(factory, alice) as session:
            assert session.execute(select(Upload)).scalars().all() == []


class TestEscapeHatches:
    """Both exist for real reasons, and both are named so that seeing one in a
    request handler is immediately suspicious."""

    def test_an_unscoped_session_sees_everything(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        seed_scan(factory, alice)
        seed_scan(factory, bob)

        with unscoped_session(factory) as session:
            assert len(session.execute(select(Scan)).scalars().all()) == 2

    def test_one_query_can_be_let_past_the_filter(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """The cache lookup needs this: the same photograph uploaded by
        somebody else is exactly the hit that saves an OpenRouter request."""
        seed_scan(factory, bob, sha256="d" * 64)

        with owned_session(factory, alice) as session:
            found = session.execute(
                unscoped(select(Upload).where(Upload.sha256 == "d" * 64))
            ).scalar_one_or_none()

        assert found is not None
        assert found.user_id == bob

    def test_letting_one_query_past_does_not_unscope_the_session(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """An escape hatch that stayed open would be worse than none, because
        it would look closed."""
        seed_scan(factory, bob)

        with owned_session(factory, alice) as session:
            session.execute(unscoped(select(Upload))).scalars().all()
            after = session.execute(select(Scan)).scalars().all()

        assert after == []

    def test_a_session_knows_whose_it_is(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            assert owner_of(session) == alice

        with unscoped_session(factory) as session:
            assert owner_of(session) is None
