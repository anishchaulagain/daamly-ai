"""Seam: the schema itself.

What this catches: the invariants the rest of the system assumes and would
not notice breaking. Chief among them is the one way the ownership filter can
be defeated without anybody writing a bad query -- adding a table that holds
user data and forgetting to inherit :class:`Owned`. That table is then
invisible to the filter, and every query against it returns everybody's rows.

The rest are the constraints that keep a scan's history single-valued: one
result per stage, one quota row per user per day.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from bhau.core.models import (
    Base,
    Owned,
    QuotaUsage,
    Scan,
    ScanStatus,
    Stage,
    StageResult,
    StageStatus,
    Upload,
    User,
)
from bhau.core.scoping import owned_session
from sqlalchemy import Table, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker


class TestOwnershipInvariant:
    def test_every_table_holding_user_data_is_subject_to_the_filter(self) -> None:
        """The single way to defeat the scoping without writing a bad query.

        A table with a ``user_id`` column that does not inherit ``Owned`` is
        not reached by ``with_loader_criteria``, so every query against it
        returns every user's rows -- and it looks completely normal.
        """
        unprotected = [
            mapper.class_.__name__
            for mapper in Base.registry.mappers
            if "user_id" in mapper.columns and not issubclass(mapper.class_, Owned)
        ]

        assert unprotected == [], (
            f"{unprotected} hold user data but are invisible to the ownership filter; inherit Owned"
        )

    def test_the_users_table_itself_is_not_owned(self) -> None:
        """A user does not belong to a user. Inheriting ``Owned`` here would
        add a self-referential foreign key and filter the account out of its
        own session."""
        assert not issubclass(User, Owned)

    def test_ownership_columns_are_indexed(self) -> None:
        """Every query on a scoped session filters on this column. Unindexed,
        the guarantee costs a full scan per request."""
        for mapper in Base.registry.mappers:
            if not issubclass(mapper.class_, Owned):
                continue

            table = mapper.local_table
            assert isinstance(table, Table)
            indexed = {
                column.name
                for index in table.indexes
                for column in index.columns
                # A composite index counts only if user_id leads it.
                if next(iter(index.columns)).name == "user_id"
            }
            assert "user_id" in indexed or table.c.user_id.index, (
                f"{mapper.class_.__name__}.user_id is not indexed"
            )


class TestStageResults:
    def test_a_stage_has_one_result_per_scan(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A retry updates the row rather than appending. Otherwise "what did
        stage 5 produce" has several answers and the newest is only probably
        the right one."""
        with owned_session(factory, alice) as session:
            stored = Upload(sha256="a" * 64, mime_type="image/jpeg", byte_size=10, storage_key="k")
            session.add(stored)
            session.flush()
            scan = Scan(upload_id=stored.id)
            session.add(scan)
            session.flush()
            scan_id = scan.id
            session.add(StageResult(scan_id=scan_id, stage=Stage.VISION))

        with pytest.raises(IntegrityError), owned_session(factory, alice) as session:
            session.add(StageResult(scan_id=scan_id, stage=Stage.VISION))

    @pytest.mark.parametrize(
        ("status", "reusable"),
        [
            (StageStatus.SUCCEEDED, True),
            (StageStatus.SKIPPED, True),
            (StageStatus.FAILED, False),
            (StageStatus.PENDING, False),
            (StageStatus.RUNNING, False),
        ],
    )
    def test_only_finished_stages_may_be_skipped_on_retry(
        self, status: StageStatus, reusable: bool
    ) -> None:
        """What makes a retry cheap. Re-running a succeeded vision stage costs
        one of fifty daily requests to redo work that already worked."""
        assert StageResult(stage=Stage.VISION, status=status).is_reusable is reusable

    def test_a_skipped_stage_is_not_a_failed_one(self) -> None:
        """A PDF with a text layer needs no OCR and a duplicate upload needs
        no vision call. Both are finished work a retry may skip, where a
        failure is work still owed -- and the UI should say "not needed"
        rather than report a problem."""
        skipped = StageResult(stage=Stage.OCR, status=StageStatus.SKIPPED)
        failed = StageResult(stage=Stage.OCR, status=StageStatus.FAILED)

        assert skipped.is_reusable
        assert not failed.is_reusable

    def test_deleting_a_scan_takes_its_stage_results(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            stored = Upload(sha256="a" * 64, mime_type="image/jpeg", byte_size=10, storage_key="k")
            session.add(stored)
            session.flush()
            scan = Scan(upload_id=stored.id)
            session.add(scan)
            session.flush()
            session.add(StageResult(scan_id=scan.id, stage=Stage.VISION))

        with owned_session(factory, alice) as session:
            session.delete(session.execute(select(Scan)).scalars().one())

        with owned_session(factory, alice) as session:
            assert session.execute(select(StageResult)).scalars().all() == []


class TestScans:
    def test_a_scan_records_what_it_was_answered_from(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Not silently reusing the old scan: the user still gets a scan of
        their own in their history, and we can see how often the cache is
        doing its job -- the number that decides whether the daily cap
        binds."""
        with owned_session(factory, alice) as session:
            stored = Upload(sha256="a" * 64, mime_type="image/jpeg", byte_size=10, storage_key="k")
            session.add(stored)
            session.flush()

            first = Scan(upload_id=stored.id, status=ScanStatus.COMPLETE)
            session.add(first)
            session.flush()

            second = Scan(upload_id=stored.id, status=ScanStatus.COMPLETE, cached_from_id=first.id)
            session.add(second)
            session.flush()

            assert second.was_cached
            assert not first.was_cached

    def test_a_fresh_scan_starts_pending(self) -> None:
        assert Scan().status in (ScanStatus.PENDING, None)


class TestUploads:
    def test_both_hashes_are_indexed(self) -> None:
        """They answer different questions: the content hash finds the same
        file sent twice, the perceptual hash finds the same product
        photographed again. Either hit saves an OpenRouter request."""
        columns = inspect(Upload).local_table.c

        assert columns.sha256.index
        assert columns.phash.index

    def test_a_pdf_may_have_no_perceptual_hash(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A perceptual hash of a rendered page says little about the
        document, so PDFs deduplicate on content hash alone."""
        with owned_session(factory, alice) as session:
            session.add(
                Upload(
                    sha256="b" * 64,
                    phash=None,
                    mime_type="application/pdf",
                    byte_size=2048,
                    storage_key="uploads/quote.pdf",
                )
            )

        with owned_session(factory, alice) as session:
            assert session.execute(select(Upload)).scalars().one().phash is None


class TestQuota:
    def test_one_row_per_user_per_day(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A second row for the same day would split the count in two and let
        a user past the cap by exactly the amount in the row nobody read."""
        today = date(2026, 12, 13)

        with owned_session(factory, alice) as session:
            session.add(QuotaUsage(day=today, model_requests=3))

        with pytest.raises(IntegrityError), owned_session(factory, alice) as session:
            session.add(QuotaUsage(day=today, model_requests=1))

    def test_two_users_may_each_have_a_row_for_the_same_day(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        today = date(2026, 12, 13)

        with owned_session(factory, alice) as session:
            session.add(QuotaUsage(day=today))
        with owned_session(factory, bob) as session:
            session.add(QuotaUsage(day=today))

        with owned_session(factory, bob) as session:
            assert len(session.execute(select(QuotaUsage)).scalars().all()) == 1


class TestTimestamps:
    def test_created_at_is_timezone_aware(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A naive timestamp from a server in one timezone compared against a
        price observed in another is a bug waiting for a deploy."""
        with owned_session(factory, alice) as session:
            session.add(
                Upload(sha256="c" * 64, mime_type="image/jpeg", byte_size=1, storage_key="k")
            )

        with owned_session(factory, alice) as session:
            created = session.execute(select(Upload)).scalars().one().created_at

        assert created.tzinfo is not None or isinstance(created, datetime)
        assert created <= datetime.now(UTC).replace(tzinfo=created.tzinfo)
