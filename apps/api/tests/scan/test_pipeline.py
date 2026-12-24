"""Seam: ScanPipeline.run().

What this catches: whether six working stages add up to a product. Each stage
is tested on its own elsewhere; nothing until now tested that they compose,
that a failure in one is survivable by the rest, or that a retry resumes
rather than restarts.

The failures that matter are all the same failure in different clothes:
spending a model request that did not need to be spent. Fifty a day is around
twenty-five scans, so a pipeline that re-runs the vision call on every retry
is not slow, it is broken by mid-afternoon.

What this misses: whether any individual stage is correct. The collaborators
here are fakes -- a real vision model, a real OCR engine and a real search are
all tested in their own suites, and loading them here would make this file too
slow to run on every save.
"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest
from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus, Upload
from bhau.core.quota import REQUESTS_PER_SCAN, QuotaExceededError, QuotaLedger
from bhau.core.scoping import owned_session
from bhau.core.storage import LocalBlobStore, StorageError
from bhau.extract.query import ProductQuery
from bhau.observe.context import CallContext
from bhau.observe.context import current as current_context
from bhau.reason.stats import PriceTable
from bhau.reason.verdict import Verdict, VerdictUnavailableError
from bhau.scan.pipeline import ScanPipeline, StageEvent
from bhau.search.listing import Listing
from bhau.search.stage import SearchOutcome
from bhau.vision.client import IdentificationError, ProductIdentity
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


def jpeg(colour: tuple[int, int, int] = (120, 80, 40)) -> bytes:
    """A real JPEG, because ingest decodes what it is given."""
    buffer = io.BytesIO()
    Image.new("RGB", (640, 480), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


class FakeVision:
    """Counts its calls, because the count is the thing under test."""

    def __init__(self, identity: ProductIdentity | None = None, fails: bool = False) -> None:
        self.identity = identity or ProductIdentity(
            brand="Dell", product_type="laptop", model_guess="Vostro 15 3520", confidence=0.86
        )
        self.fails = fails
        self.calls = 0

    def identify(self, image: bytes, mime_type: str = "image/jpeg") -> ProductIdentity:
        self.calls += 1
        if self.fails:
            raise IdentificationError("every vision model failed")
        return self.identity


class FakeSearch:
    def __init__(self, listings: list[Listing] | None = None, skipped: bool = False) -> None:
        self.listings = listings if listings is not None else _listings()
        self.skipped = skipped
        self.calls = 0

    def run(self, query: ProductQuery) -> SearchOutcome:
        self.calls += 1
        if self.skipped:
            return SearchOutcome(skipped=True)
        return SearchOutcome(listings=self.listings, searched_stores=["neostore.com.np"])


class FakeVerdict:
    def __init__(self, fails: bool = False) -> None:
        self.fails = fails
        self.calls = 0

    def explain(self, product: str, table: PriceTable) -> Verdict:
        self.calls += 1
        if self.fails:
            raise VerdictUnavailableError("every verdict model failed")
        return Verdict(
            recommendation="Buy the cheapest with a warranty.",
            cites=["1"],
            spread_explanation="The cheap one is a grey import.",
            model_used="fake:free",
        )


def _listings() -> list[Listing]:
    return [
        Listing(
            url="https://neostore.com.np/p/1",
            title="Dell Vostro 15 3520 Laptop - Official Warranty",
            store="neostore.com.np",
            price_npr=126_919,
        ),
        Listing(
            url="https://smartdoko.com/p/2",
            title="Dell Vostro 3520 Laptop - Grey Import, No Warranty",
            store="smartdoko.com",
            price_npr=118_000,
        ),
    ]


@pytest.fixture
def vision() -> FakeVision:
    return FakeVision()


@pytest.fixture
def search() -> FakeSearch:
    return FakeSearch()


@pytest.fixture
def verdict() -> FakeVerdict:
    return FakeVerdict()


@pytest.fixture
def pipeline(
    factory: sessionmaker[Session],
    vision: FakeVision,
    search: FakeSearch,
    verdict: FakeVerdict,
) -> ScanPipeline:
    return ScanPipeline(factory, vision=vision, search=search, verdict=verdict)


class TestTheHappyPath:
    def test_a_scan_runs_every_stage_and_produces_a_table(
        self, pipeline: ScanPipeline, alice: uuid.UUID
    ) -> None:
        report = pipeline.run(alice, jpeg())

        assert report.status is ScanStatus.COMPLETE
        assert report.query is not None
        assert report.query.brand == "Dell"
        assert report.table.best is not None
        assert report.table.best.landed_npr == 118_000

    def test_the_verdict_is_attached(
        self, pipeline: ScanPipeline, alice: uuid.UUID, verdict: FakeVerdict
    ) -> None:
        report = pipeline.run(alice, jpeg())

        assert verdict.calls == 1
        assert report.verdict.recommendation

    def test_every_stage_reports_progress_in_order(
        self, pipeline: ScanPipeline, alice: uuid.UUID
    ) -> None:
        """The scan page streams these. Each one carries a line already fit to
        show rather than a status the UI has to find words for."""
        seen: list[StageEvent] = []
        pipeline.run(alice, jpeg(), on_progress=seen.append)

        assert [event.stage for event in seen] == [
            Stage.INGEST,
            Stage.VISION,
            Stage.OCR,
            Stage.EXTRACT,
            Stage.SEARCH,
            Stage.MATCH,
            Stage.REASON,
        ]
        assert all(event.detail for event in seen)

    def test_the_scan_is_persisted_as_complete(
        self, pipeline: ScanPipeline, alice: uuid.UUID, factory: sessionmaker[Session]
    ) -> None:
        report = pipeline.run(alice, jpeg())

        with owned_session(factory, alice) as session:
            stored = session.execute(select(Scan)).scalars().one()

        assert stored.id == report.scan_id
        assert stored.status is ScanStatus.COMPLETE
        assert stored.completed_at is not None


class TestRetriesDoNotRespend:
    """The reason stage output is persisted at all."""

    def test_a_succeeded_stage_is_read_back_rather_than_re_run(
        self,
        factory: sessionmaker[Session],
        alice: uuid.UUID,
        vision: FakeVision,
    ) -> None:
        """A search failure must not cost the vision call again. At fifty
        requests a day, re-running stage 1 on every retry empties the
        allowance by mid-afternoon."""
        failing = FakeSearch(skipped=True)
        pipeline = ScanPipeline(factory, vision=vision, search=failing)

        first = pipeline.run(alice, jpeg())
        assert first.status is ScanStatus.FAILED
        assert vision.calls == 1

        # Retry the same scan now that search works.
        retried = ScanPipeline(factory, vision=vision, search=FakeSearch())
        report = retried.resume(alice, first.scan_id, jpeg())

        assert report.status is ScanStatus.COMPLETE
        assert vision.calls == 1, "the vision call was spent twice"

    def test_a_reused_stage_says_it_was_skipped(
        self,
        factory: sessionmaker[Session],
        alice: uuid.UUID,
        vision: FakeVision,
    ) -> None:
        first = ScanPipeline(factory, vision=vision, search=FakeSearch(skipped=True)).run(
            alice, jpeg()
        )

        seen: list[StageEvent] = []
        ScanPipeline(factory, vision=vision, search=FakeSearch()).resume(
            alice, first.scan_id, jpeg(), on_progress=seen.append
        )

        vision_events = [event for event in seen if event.stage is Stage.VISION]
        assert vision_events[0].status is StageStatus.SKIPPED

    def test_an_unreadable_stored_payload_redoes_the_stage(
        self,
        factory: sessionmaker[Session],
        alice: uuid.UUID,
        vision: FakeVision,
    ) -> None:
        """A schema change should cost a redo, not a failed scan."""
        first = ScanPipeline(factory, vision=vision, search=FakeSearch(skipped=True)).run(
            alice, jpeg()
        )

        with owned_session(factory, alice) as session:
            row = session.execute(
                select(StageResult).where(
                    StageResult.scan_id == first.scan_id, StageResult.stage == Stage.VISION
                )
            ).scalar_one()
            row.payload = {"this": "is not a product identity"}

        report = ScanPipeline(factory, vision=vision, search=FakeSearch()).resume(
            alice, first.scan_id, jpeg()
        )

        assert report.status is ScanStatus.COMPLETE
        assert vision.calls == 2, "an unreadable payload should force a redo"


class TestSurvivableFailures:
    def test_a_failed_verdict_still_returns_the_table(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """The table is the product; the prose is help on top of it. Failing
        a scan because a free model was rate-limited would throw away the
        work that actually answers the question."""
        pipeline = ScanPipeline(
            factory, vision=vision, search=FakeSearch(), verdict=FakeVerdict(fails=True)
        )

        report = pipeline.run(alice, jpeg())

        assert report.status is ScanStatus.COMPLETE
        assert report.table.best is not None
        assert not report.verdict.is_grounded

    def test_no_verdict_model_configured_is_not_a_failure(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch())

        report = pipeline.run(alice, jpeg())

        assert report.status is ScanStatus.COMPLETE
        assert report.table.rows

    def test_ocr_being_unavailable_does_not_stop_the_scan(
        self, pipeline: ScanPipeline, alice: uuid.UUID
    ) -> None:
        """OCR adds precision; the vision model's answer is enough to search
        on without it."""
        report = pipeline.run(alice, jpeg())

        assert report.status is ScanStatus.COMPLETE

    def test_a_failed_identification_stops_the_scan(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Searching on nothing returns prices for nothing in particular."""
        pipeline = ScanPipeline(factory, vision=FakeVision(fails=True), search=FakeSearch())

        report = pipeline.run(alice, jpeg())

        assert report.status is ScanStatus.FAILED
        assert report.failure_reason is not None

    def test_a_failure_is_recorded_on_the_stage_that_caused_it(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """So a retry resumes there rather than at the beginning."""
        pipeline = ScanPipeline(factory, vision=FakeVision(fails=True), search=FakeSearch())
        report = pipeline.run(alice, jpeg())

        with owned_session(factory, alice) as session:
            rows = {
                row.stage: row
                for row in session.execute(
                    select(StageResult).where(StageResult.scan_id == report.scan_id)
                )
                .scalars()
                .all()
            }

        assert rows[Stage.VISION].status is StageStatus.FAILED
        assert rows[Stage.VISION].error


class TestQuota:
    def test_a_scan_reserves_before_it_calls_anything(
        self, pipeline: ScanPipeline, alice: uuid.UUID, factory: sessionmaker[Session]
    ) -> None:
        pipeline.run(alice, jpeg())

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == REQUESTS_PER_SCAN

    def test_a_user_with_nothing_left_is_turned_away_before_any_work(
        self,
        factory: sessionmaker[Session],
        alice: uuid.UUID,
        vision: FakeVision,
    ) -> None:
        """A scan that stops halfway has spent a request and produced
        nothing, so the decision comes first."""
        pipeline = ScanPipeline(
            factory, vision=vision, search=FakeSearch(), daily_limit=REQUESTS_PER_SCAN
        )
        pipeline.run(alice, jpeg())

        with pytest.raises(QuotaExceededError):
            pipeline.run(alice, jpeg((10, 200, 10)))

        assert vision.calls == 1

    def test_a_failed_scan_still_costs_its_reservation(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A call that reached OpenRouter and errored has been counted
        upstream whatever happened to the answer. Refunding it here would let
        a user retry a failing scan without limit."""
        pipeline = ScanPipeline(factory, vision=FakeVision(fails=True), search=FakeSearch())
        pipeline.run(alice, jpeg())

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == REQUESTS_PER_SCAN


class TestDuplicateUploads:
    def test_the_same_file_twice_spends_nothing_the_second_time(
        self, pipeline: ScanPipeline, alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """The plan's primary defence against the daily cap, and the one
        verification it names explicitly."""
        pipeline.run(alice, jpeg())
        second = pipeline.run(alice, jpeg())

        assert second.was_cached
        assert vision.calls == 1

    def test_a_cached_scan_still_answers_the_question(
        self, pipeline: ScanPipeline, alice: uuid.UUID
    ) -> None:
        """Answering instantly is only useful if it answers."""
        pipeline.run(alice, jpeg())
        second = pipeline.run(alice, jpeg())

        assert second.query is not None
        assert second.query.brand == "Dell"
        assert second.table.best is not None
        assert second.table.best.landed_npr == 118_000

    def test_the_reservation_is_refunded(
        self, pipeline: ScanPipeline, alice: uuid.UUID, factory: sessionmaker[Session]
    ) -> None:
        pipeline.run(alice, jpeg())
        pipeline.run(alice, jpeg())

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == REQUESTS_PER_SCAN

    def test_the_user_still_gets_a_scan_of_their_own(
        self, pipeline: ScanPipeline, alice: uuid.UUID, factory: sessionmaker[Session]
    ) -> None:
        """Rather than being handed somebody else's row. It points at where
        the answer came from."""
        first = pipeline.run(alice, jpeg())
        second = pipeline.run(alice, jpeg())

        assert second.scan_id != first.scan_id

        with owned_session(factory, alice) as session:
            stored = session.execute(select(Scan).where(Scan.id == second.scan_id)).scalar_one()

        assert stored.cached_from_id == first.scan_id

    def test_another_users_scan_of_the_same_photo_is_reused(
        self, pipeline: ScanPipeline, alice: uuid.UUID, bob: uuid.UUID, vision: FakeVision
    ) -> None:
        """Where most of the saving comes from: the second person to
        photograph a Vostro 3520 gets an answer for nothing."""
        pipeline.run(alice, jpeg())
        theirs = pipeline.run(bob, jpeg())

        assert theirs.was_cached
        assert vision.calls == 1

    def test_a_different_photo_is_not_treated_as_a_duplicate(
        self, pipeline: ScanPipeline, alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """Returning the wrong cached scan answers a question nobody asked,
        with a price for a different product."""
        pipeline.run(alice, jpeg((255, 0, 0)))
        second = pipeline.run(alice, _checkerboard())

        assert not second.was_cached
        assert vision.calls == 2

    def test_a_cached_scan_reports_why_it_was_instant(
        self, pipeline: ScanPipeline, alice: uuid.UUID
    ) -> None:
        pipeline.run(alice, jpeg())
        second = pipeline.run(alice, jpeg())

        assert second.cached_from is not None
        assert "identical file" in second.cached_from.reason


class TestIsolation:
    def test_a_scan_belongs_to_the_user_who_ran_it(
        self, pipeline: ScanPipeline, alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        pipeline.run(alice, jpeg())

        with owned_session(pipeline._factory, bob) as session:
            assert session.execute(select(Scan)).scalars().all() == []


def _checkerboard() -> bytes:
    """An image with a perceptual hash nothing like a flat colour."""
    image = Image.new("RGB", (640, 480), (255, 255, 255))
    for x in range(0, 640, 40):
        for y in range(0, 480, 40):
            if (x // 40 + y // 40) % 2:
                for i in range(x, min(x + 40, 640)):
                    for j in range(y, min(y + 40, 480)):
                        image.putpixel((i, j), (0, 0, 0))

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


def quotation_pdf(item: str = "Dell Vostro 15 3520 Laptop") -> bytes:
    """A text-layer PDF quotation, the shape Nepali shops send."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 90), "KATHMANDU COMPUTER CENTRE  PAN 601234567", fontsize=11)
    page.insert_text((60, 130), f"Item: {item}", fontsize=11)
    page.insert_text((60, 150), "Memory: 16GB DDR4   Storage: 512GB SSD", fontsize=10)
    page.insert_text((60, 180), "Total: Rs 1,31,500", fontsize=11)
    return bytes(doc.tobytes())


class FakeReader:
    def __init__(self, fails: bool = False) -> None:
        self.fails = fails
        self.texts: list[str] = []

    def identify(self, text: str) -> ProductIdentity:
        self.texts.append(text)
        if self.fails:
            raise IdentificationError("every text model failed")
        return ProductIdentity(
            brand="Dell", product_type="laptop", model_guess="Vostro 15 3520", confidence=0.9
        )


class TestQuotations:
    """Found live: a PDF reading "Item: Dell Vostro 15 3520 Laptop" produced
    a query with no brand and no model, because only the vision model ever
    supplied either and a text-layer PDF rightly skips it."""

    def test_a_quotation_is_read_and_searched(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        reader = FakeReader()
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch(), reader=reader)

        report = pipeline.run(alice, quotation_pdf())

        assert report.status is ScanStatus.COMPLETE
        assert report.query is not None
        assert report.query.display_name == "Dell Vostro 15 3520"
        assert "Dell Vostro 15 3520" in reader.texts[0]
        assert vision.calls == 0, "a PDF has no image; the vision model must not be called"

    def test_the_quotations_own_price_is_kept_for_comparison(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """The quoted price is what the whole comparison judges."""
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch(), reader=FakeReader())

        report = pipeline.run(alice, quotation_pdf())

        assert report.query is not None
        assert 131_500 in report.query.observed_prices_npr

    def test_capacities_from_the_text_still_constrain_matching(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch(), reader=FakeReader())

        report = pipeline.run(alice, quotation_pdf())

        assert report.query is not None
        assert report.query.variant.storage == "512GB"

    def test_reading_a_quotation_costs_no_more_than_a_photo(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """The reader spends the request vision would have spent, so the
        reservation still covers the whole scan."""
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch(), reader=FakeReader())

        pipeline.run(alice, quotation_pdf())

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == REQUESTS_PER_SCAN

    def test_a_failed_read_stops_the_scan_with_a_reason(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        pipeline = ScanPipeline(
            factory, vision=vision, search=FakeSearch(), reader=FakeReader(fails=True)
        )

        report = pipeline.run(alice, quotation_pdf())

        assert report.status is ScanStatus.FAILED
        assert report.failure_reason is not None
        assert "quotation" in report.failure_reason.lower()

    def test_without_a_reader_a_quotation_still_degrades_cleanly(
        self, factory: sessionmaker[Session], alice: uuid.UUID, vision: FakeVision
    ) -> None:
        """No key configured: the old behaviour, not a crash -- and no
        product name invented to fill the gap. Whether the search then runs
        is the real search stage's decision (it pauses for confirmation),
        which this fake does not model."""
        pipeline = ScanPipeline(factory, vision=vision, search=FakeSearch())

        report = pipeline.run(alice, quotation_pdf())

        assert vision.calls == 0
        assert report.query is not None
        assert report.query.brand is None
        assert report.query.needs_confirmation


class TestAttribution:
    def test_model_calls_run_inside_the_scans_context(
        self, factory: sessionmaker[Session], search: FakeSearch, alice: uuid.UUID
    ) -> None:
        """So the recorder can charge each call to the right user and scan,
        without the scan id being threaded through every client."""
        seen: list[CallContext | None] = []

        class WatchingVision(FakeVision):
            def identify(self, image: bytes, mime_type: str = "image/jpeg") -> ProductIdentity:
                seen.append(current_context())
                return super().identify(image, mime_type)

        pipeline = ScanPipeline(factory, vision=WatchingVision(), search=search)
        report = pipeline.run(alice, jpeg())

        (context,) = seen
        assert context is not None
        assert context.user_id == alice
        assert context.scan_id == report.scan_id
        assert current_context() is None


class TestKeepingTheOriginal:
    """The original bytes are kept so a failed scan can be retried without
    the file, under a key that belongs to the user."""

    def test_the_original_is_stored_under_the_users_key(
        self, factory: sessionmaker[Session], alice: uuid.UUID, tmp_path: Path
    ) -> None:
        store = LocalBlobStore(tmp_path)
        data = jpeg()
        ScanPipeline(factory, vision=FakeVision(), search=FakeSearch(), store=store).run(
            alice, data
        )

        with owned_session(factory, alice) as session:
            upload = session.execute(select(Upload)).scalar_one()

        assert upload.storage_key.startswith(f"uploads/{alice}/")
        assert upload.mime_type == "image/jpeg"
        assert upload.byte_size == len(data)
        assert store.get(upload.storage_key) == data

    def test_a_store_that_fails_does_not_fail_the_scan(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        class Broken:
            def put(self, key: str, data: bytes, content_type: str) -> None:
                raise StorageError("MinIO is down")

            def get(self, key: str) -> bytes:
                raise StorageError("MinIO is down")

            def exists(self, key: str) -> bool:
                return False

        report = ScanPipeline(
            factory, vision=FakeVision(), search=FakeSearch(), store=Broken()
        ).run(alice, jpeg())

        assert report.status is ScanStatus.COMPLETE

    def test_a_failed_scan_resumes_from_the_kept_original(
        self, factory: sessionmaker[Session], alice: uuid.UUID, tmp_path: Path
    ) -> None:
        store = LocalBlobStore(tmp_path)
        failed = ScanPipeline(
            factory, vision=FakeVision(fails=True), search=FakeSearch(), store=store
        ).run(alice, jpeg())
        assert failed.status is ScanStatus.FAILED

        with owned_session(factory, alice) as session:
            upload = session.execute(select(Upload)).scalar_one()

        retried = ScanPipeline(
            factory, vision=FakeVision(), search=FakeSearch(), store=store
        ).resume(alice, failed.scan_id, store.get(upload.storage_key))

        assert retried.status is ScanStatus.COMPLETE
