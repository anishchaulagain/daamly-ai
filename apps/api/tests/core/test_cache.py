"""Seam: find_cached_scan().

What this catches: the plan's primary defence against the daily request cap.
Fifty requests a day is roughly twenty-five scans, and the same product gets
photographed repeatedly -- by one person comparing before they buy, by several
people in a week, by anyone who reloads. Every hit here is a scan that costs
nothing.

Two failures matter in opposite directions. Missing a hit wastes requests that
cannot be got back until midnight. Returning a *wrong* hit answers a question
nobody asked, with a price for a different product -- which is far worse, so
the thresholds are set to miss rather than to guess.

What this misses: whether two perceptual hashes five bits apart really are the
same photograph. That is a property of the hash, not of this code.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from bhau.core.cache import MAX_AGE, PHASH_DISTANCE, find_cached_scan
from bhau.core.models import Scan, ScanStatus, Upload
from bhau.core.scoping import owned_session, unscoped_session
from sqlalchemy.orm import Session, sessionmaker

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

# A 64-bit perceptual hash and a neighbour one bit away -- the same photograph
# after a JPEG round trip.
PHASH = "f0e1d2c3b4a59687"
PHASH_ONE_BIT_OFF = "f0e1d2c3b4a59686"
PHASH_UNRELATED = "0f1e2d3c4b5a6978"


def seed(
    factory: sessionmaker[Session],
    user_id: uuid.UUID,
    *,
    sha256: str = "a" * 64,
    phash: str | None = PHASH,
    status: ScanStatus = ScanStatus.COMPLETE,
    created_at: datetime = NOW,
    cached_from_id: uuid.UUID | None = None,
) -> uuid.UUID:
    with owned_session(factory, user_id) as session:
        upload = Upload(
            sha256=sha256,
            phash=phash,
            mime_type="image/jpeg",
            byte_size=1024,
            storage_key=f"uploads/{sha256[:8]}.jpg",
            created_at=created_at,
        )
        session.add(upload)
        session.flush()

        scan = Scan(
            upload_id=upload.id,
            status=status,
            created_at=created_at,
            cached_from_id=cached_from_id,
        )
        session.add(scan)
        session.flush()
        return scan.id


class TestExactMatches:
    def test_the_same_file_is_answered_from_cache(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        scan_id = seed(factory, alice)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.scan_id == scan_id
        assert hit.exact

    def test_a_different_file_is_not(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        seed(factory, alice)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="z" * 64, phash=PHASH_UNRELATED, now=NOW)

        assert hit is None

    def test_an_empty_database_returns_nothing(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            assert find_cached_scan(session, sha256="a" * 64, phash=PHASH, now=NOW) is None


class TestPerceptualMatches:
    def test_the_same_photo_re_encoded_is_a_hit(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A JPEG round trip moves a few bits. Requiring an exact perceptual
        match would make the hash pointless -- that is what sha256 is for."""
        scan_id = seed(factory, alice)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(
                session, sha256="different" * 8, phash=PHASH_ONE_BIT_OFF, now=NOW
            )

        assert hit is not None
        assert hit.scan_id == scan_id
        assert not hit.exact

    def test_an_unrelated_photo_is_not_a_hit(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Returning the wrong scan is far worse than missing one: it answers
        with a price for a different product."""
        seed(factory, alice)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="z" * 64, phash=PHASH_UNRELATED, now=NOW)

        assert hit is None

    def test_an_upload_with_no_perceptual_hash_falls_back_to_the_file_hash(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """PDFs. A perceptual hash of a rendered page says little about the
        document."""
        scan_id = seed(factory, alice, sha256="p" * 64, phash=None)

        with owned_session(factory, alice) as session:
            exact = find_cached_scan(session, sha256="p" * 64, phash=None, now=NOW)
            miss = find_cached_scan(session, sha256="q" * 64, phash=None, now=NOW)

        assert exact is not None
        assert exact.scan_id == scan_id
        assert miss is None

    def test_the_threshold_is_loose_enough_to_help_and_tight_enough_to_trust(
        self,
    ) -> None:
        """Zero would not survive a JPEG round trip; above about ten, two
        black laptops on two desks start colliding."""
        assert 0 < PHASH_DISTANCE <= 10


class TestFreshness:
    def test_a_stale_scan_is_not_served(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Prices move. A week-old comparison is worse than none because it
        looks current, and the whole product is a claim about today."""
        seed(factory, alice, created_at=NOW - timedelta(days=3))

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, phash=PHASH, now=NOW)

        assert hit is None

    def test_a_recent_scan_is(self, factory: sessionmaker[Session], alice: uuid.UUID) -> None:
        seed(factory, alice, created_at=NOW - timedelta(hours=2))

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.age == timedelta(hours=2)

    def test_the_window_is_a_day_at_most(self) -> None:
        assert timedelta(hours=24) >= MAX_AGE

    def test_the_newest_matching_scan_wins(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        seed(factory, alice, created_at=NOW - timedelta(hours=10))
        newest = seed(factory, alice, created_at=NOW - timedelta(hours=1))

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.scan_id == newest


class TestWhatIsEligible:
    def test_an_unfinished_scan_is_not_served(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Reusing a half-finished scan hands back a partial answer that
        looks whole."""
        seed(factory, alice, status=ScanStatus.RUNNING)

        with owned_session(factory, alice) as session:
            assert find_cached_scan(session, sha256="a" * 64, now=NOW) is None

    def test_a_failed_scan_is_not_served(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        seed(factory, alice, status=ScanStatus.FAILED)

        with owned_session(factory, alice) as session:
            assert find_cached_scan(session, sha256="a" * 64, now=NOW) is None

    def test_a_cache_hit_never_chains_off_another_cache_hit(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """The age would be measured from the copy rather than from the scan
        that did the work, so a chain of hits could serve a day-old answer
        indefinitely."""
        original = seed(factory, alice, created_at=NOW - timedelta(hours=20))
        seed(factory, alice, created_at=NOW - timedelta(minutes=5), cached_from_id=original)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.scan_id == original
        assert hit.age == timedelta(hours=20)


class TestAcrossUsers:
    def test_another_users_scan_of_the_same_photo_is_a_hit(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """Where most of the saving comes from: the second person to
        photograph a Vostro 3520 gets an answer for nothing. What is reused
        is the pipeline's output about a product, not anybody's scan
        record."""
        bobs = seed(factory, bob)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.scan_id == bobs

    def test_the_lookup_does_not_unscope_the_rest_of_the_session(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """The widening is one query's, not the session's. An escape hatch
        that stayed open would be worse than none, because it would look
        closed."""
        seed(factory, bob)

        with owned_session(factory, alice) as session:
            find_cached_scan(session, sha256="a" * 64, now=NOW)
            from sqlalchemy import select

            assert session.execute(select(Scan)).scalars().all() == []

    def test_it_works_on_a_session_with_no_owner_too(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Background re-scrape workers run unscoped."""
        scan_id = seed(factory, alice)

        with unscoped_session(factory) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert hit.scan_id == scan_id


class TestReason:
    def test_a_hit_explains_itself(self, factory: sessionmaker[Session], alice: uuid.UUID) -> None:
        """The user is being shown an answer they did not just wait for, and
        should be told why it arrived instantly."""
        seed(factory, alice, created_at=NOW - timedelta(hours=3))

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="a" * 64, now=NOW)

        assert hit is not None
        assert "identical file" in hit.reason
        assert "3h ago" in hit.reason

    def test_a_perceptual_hit_says_it_was_perceptual(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """The same file is unarguable; the same photograph is a judgement
        the user may want to override."""
        seed(factory, alice)

        with owned_session(factory, alice) as session:
            hit = find_cached_scan(session, sha256="z" * 64, phash=PHASH_ONE_BIT_OFF, now=NOW)

        assert hit is not None
        assert "near-identical" in hit.reason
