"""Running a scan end to end.

Six stages exist and until now composed nowhere. This is the part that turns
them into a product: it runs them in order, persists what each one produced,
and -- the point of the whole arrangement -- never asks a stage to do work
that has already been done.

Three rules govern that, and all three come from the same arithmetic. Fifty
model requests a day is roughly twenty-five scans.

**A stage that succeeded is never re-run.** Its output is read back from the
database instead. A retry after a search failure costs nothing from the
allowance, because the vision call is already answered.

**The allowance is reserved before the first call and refunded if unused.** A
scan that turns out to be a duplicate gives its reservation back; one that
cannot afford to finish is declined before it starts, because a scan that
stops halfway has spent a request and produced nothing.

**A duplicate upload is answered from the earlier scan.** The user still gets
a scan of their own -- it simply points at where the answer came from.

Failure is per stage and mostly survivable. OCR failing on a blurry photo
leaves the vision model's answer intact and the scan continues; search failing
means there is nothing to compare and the scan stops. What cannot continue is
recorded as a failure on the stage that caused it, so a retry resumes there
rather than at the beginning.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from bhau.core.cache import CacheHit, find_cached_scan
from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus, Upload
from bhau.core.quota import DEFAULT_DAILY_REQUESTS, REQUESTS_PER_SCAN, QuotaLedger
from bhau.core.scoping import owned_session
from bhau.core.storage import BlobStore, StorageError, upload_key
from bhau.extract.fuse import fuse
from bhau.extract.query import ProductQuery
from bhau.ingest.stage import IngestResult, ingest
from bhau.match.match import MatchOutcome, match_all
from bhau.observe.context import scan_context
from bhau.ocr.barcode import Barcode, decode_barcodes
from bhau.ocr.text import OcrEngine, OcrResult, extract_text
from bhau.ocr.tokens import harvest_tokens
from bhau.reason.stats import PriceTable, build_price_table
from bhau.reason.verdict import Verdict, VerdictError
from bhau.search.listing import Listing
from bhau.search.stage import SearchOutcome
from bhau.vision.client import ProductIdentity, VisionError

from . import serde

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("bhau.scan")

# The stages that spend a model request. Everything else runs locally and
# costs nothing, which is what makes a resume so much cheaper than a scan.
BILLED_STAGES = (Stage.VISION, Stage.REASON)


class VisionStage(Protocol):
    def identify(self, image: bytes, mime_type: str = ...) -> ProductIdentity: ...


class TextReaderStage(Protocol):
    def identify(self, text: str) -> ProductIdentity: ...


class SearchStageLike(Protocol):
    def run(self, query: ProductQuery) -> SearchOutcome: ...


class VerdictStage(Protocol):
    def explain(self, product: str, table: PriceTable) -> Verdict: ...


@dataclass(frozen=True, slots=True)
class StageEvent:
    """One step finishing, for the progress stream.

    The plan's scan page reports "ingested -> identified -> OCR -> searched 9
    retailers -> matched 23 listings -> done", so each event carries a line
    already fit to show rather than a status the UI has to find words for.
    """

    stage: Stage
    status: StageStatus
    detail: str


ProgressCallback = Callable[[StageEvent], None]


@dataclass(frozen=True, slots=True)
class ScanReport:
    """Everything one scan produced."""

    scan_id: UUID
    status: ScanStatus
    query: ProductQuery | None = None
    table: PriceTable = field(default_factory=PriceTable)
    verdict: Verdict = field(default_factory=Verdict)
    outcome: MatchOutcome = field(default_factory=MatchOutcome)
    events: list[StageEvent] = field(default_factory=list)
    cached_from: CacheHit | None = None
    failure_reason: str | None = None

    @property
    def was_cached(self) -> bool:
        return self.cached_from is not None

    @property
    def needs_confirmation(self) -> bool:
        """Whether the user should confirm the product before we search.

        The plan pauses here deliberately: confirming costs one interaction
        and searching on a wrong model number costs a request and returns
        prices for a different product.
        """
        return self.query is not None and self.query.needs_confirmation


class ScanFailedError(RuntimeError):
    """The scan could not produce a comparison."""


class ScanPipeline:
    """Runs an upload through every stage, persisting as it goes."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        vision: VisionStage,
        search: SearchStageLike,
        ocr_engine: OcrEngine | None = None,
        verdict: VerdictStage | None = None,
        reader: TextReaderStage | None = None,
        daily_limit: int = DEFAULT_DAILY_REQUESTS,
        store: BlobStore | None = None,
    ) -> None:
        self._factory = factory
        self._vision = vision
        self._reader = reader
        self._search = search
        self._ocr_engine = ocr_engine
        self._verdict = verdict
        self._daily_limit = daily_limit
        self._store = store

    def run(
        self,
        user_id: UUID,
        data: bytes,
        filename: str | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> ScanReport:
        """Scan an upload.

        Raises:
            QuotaExceededError: the user cannot afford a scan today.
            UnsupportedUploadError: the file is not a readable image or PDF.
            ScanFailedError: a stage the comparison depends on could not run.
        """
        events: list[StageEvent] = []

        def record(stage: Stage, status: StageStatus, detail: str) -> None:
            event = StageEvent(stage=stage, status=status, detail=detail)
            events.append(event)
            if on_progress is not None:
                on_progress(event)

        with owned_session(self._factory, user_id) as session:
            ledger = QuotaLedger(session, limit=self._daily_limit)

            # Reserved before anything is read, so a user with nothing left is
            # turned away rather than part-way through a scan they cannot
            # finish. Raises QuotaExceededError, which the caller renders as
            # "try again tomorrow" rather than as a failure.
            ledger.reserve(REQUESTS_PER_SCAN)

            ingested = ingest(data, filename)
            upload = self._store_upload(session, user_id, ingested, data, filename)
            record(Stage.INGEST, StageStatus.SUCCEEDED, _ingest_detail(ingested))

            hit = find_cached_scan(session, sha256=ingested.sha256, phash=ingested.perceptual_hash)
            if hit is not None:
                # Give the reservation back: this scan will not call anything.
                ledger.refund(REQUESTS_PER_SCAN)
                return self._serve_from_cache(session, upload, hit, events, record)

            scan = Scan(upload_id=upload.id, status=ScanStatus.RUNNING)
            session.add(scan)
            session.flush()

            try:
                return self._run_stages(session, scan, ingested, events, record)
            except ScanFailedError as failure:
                scan.status = ScanStatus.FAILED
                scan.failure_reason = str(failure)
                scan.completed_at = datetime.now(UTC)
                return ScanReport(
                    scan_id=scan.id,
                    status=ScanStatus.FAILED,
                    events=events,
                    failure_reason=str(failure),
                )

    def resume(
        self,
        user_id: UUID,
        scan_id: UUID,
        data: bytes,
        on_progress: ProgressCallback | None = None,
    ) -> ScanReport:
        """Re-run a scan, reusing every stage that already finished.

        This is what per-stage persistence is *for*. A scan that failed at
        search has a vision answer already paid for, and resuming it should
        cost what is still outstanding -- which is usually nothing.

        The bytes are passed back in rather than read from the database. The
        original lives in object storage; the row only records where.

        Raises:
            ScanFailedError: no such scan, or it belongs to somebody else. The
                session is scoped, so another user's scan is simply not there.
        """
        events: list[StageEvent] = []

        def record(stage: Stage, status: StageStatus, detail: str) -> None:
            event = StageEvent(stage=stage, status=status, detail=detail)
            events.append(event)
            if on_progress is not None:
                on_progress(event)

        with owned_session(self._factory, user_id) as session:
            scan = session.execute(select(Scan).where(Scan.id == scan_id)).scalar_one_or_none()
            if scan is None:
                raise ScanFailedError(f"No scan {scan_id} to resume")

            outstanding = self._outstanding(session, scan)
            if outstanding:
                # Only what is still owed. Charging the full two requests for
                # a resume would make retrying a search failure as expensive
                # as starting over, which is the behaviour this whole design
                # exists to avoid.
                QuotaLedger(session, limit=self._daily_limit).reserve(outstanding)

            scan.status = ScanStatus.RUNNING
            scan.failure_reason = None

            ingested = ingest(data)
            record(Stage.INGEST, StageStatus.SKIPPED, "Already ingested")

            try:
                return self._run_stages(session, scan, ingested, events, record)
            except ScanFailedError as failure:
                scan.status = ScanStatus.FAILED
                scan.failure_reason = str(failure)
                scan.completed_at = datetime.now(UTC)
                return ScanReport(
                    scan_id=scan.id,
                    status=ScanStatus.FAILED,
                    events=events,
                    failure_reason=str(failure),
                )

    def _outstanding(self, session: Session, scan: Scan) -> int:
        """How many model requests this scan still has to make.

        Counted from what is already stored rather than assumed, so a resume
        after the verdict failed costs one request and a resume after search
        failed costs none.
        """
        done = {
            row.stage
            for row in session.execute(select(StageResult).where(StageResult.scan_id == scan.id))
            .scalars()
            .all()
            if row.is_reusable
        }
        return sum(1 for stage in BILLED_STAGES if stage not in done)

    # -- stages -------------------------------------------------------------

    def _run_stages(
        self,
        session: Session,
        scan: Scan,
        ingested: IngestResult,
        events: list[StageEvent],
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ScanReport:
        """Run every stage, attributed to this scan.

        Everything inside -- model calls, log lines, spans -- is tagged with
        the scan and its user, so its cost and its story can be read back.
        """
        with (
            scan_context(scan.user_id, scan.id),
            tracer.start_as_current_span("scan") as span,
        ):
            span.set_attribute("bhau.scan.id", str(scan.id))
            try:
                return self._stages(session, scan, ingested, events, record)
            except ScanFailedError as failure:
                span.set_status(Status(StatusCode.ERROR, str(failure)))
                raise

    def _stages(
        self,
        session: Session,
        scan: Scan,
        ingested: IngestResult,
        events: list[StageEvent],
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ScanReport:
        with tracer.start_as_current_span("scan.vision"):
            identity = self._vision_stage(session, scan, ingested, record)
        with tracer.start_as_current_span("scan.ocr"):
            ocr, barcodes = self._ocr_stage(session, scan, ingested, record)

        with tracer.start_as_current_span("scan.extract"):
            query = self._extract_stage(session, scan, identity, ocr, barcodes, record)
        with tracer.start_as_current_span("scan.search"):
            listings = self._search_stage(session, scan, query, record)

        with tracer.start_as_current_span("scan.match"):
            outcome = match_all(query, listings)
        self._write(session, scan, Stage.MATCH, StageStatus.SUCCEEDED, None)
        record(
            Stage.MATCH,
            StageStatus.SUCCEEDED,
            f"Matched {len(outcome.comparable)} of {len(listings)} listings"
            + (f", {len(outcome.variants)} other variants" if outcome.variants else ""),
        )

        table = build_price_table(outcome)
        with tracer.start_as_current_span("scan.reason"):
            verdict = self._verdict_stage(session, scan, query, table, record)

        scan.status = ScanStatus.COMPLETE
        scan.completed_at = datetime.now(UTC)

        return ScanReport(
            scan_id=scan.id,
            status=ScanStatus.COMPLETE,
            query=query,
            table=table,
            verdict=verdict,
            outcome=outcome,
            events=events,
        )

    def _vision_stage(
        self,
        session: Session,
        scan: Scan,
        ingested: IngestResult,
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ProductIdentity:
        """Identify the product. The one stage whose failure is fatal and
        whose repetition is expensive."""
        cached = self._reuse(session, scan, Stage.VISION, serde.identity_from_payload)
        if cached is not None:
            record(Stage.VISION, StageStatus.SKIPPED, "Already identified")
            return cached

        if ingested.image is None:
            # A text-layer PDF has no picture to look at, and its own text is
            # a better description than a vision model could infer from a
            # rendered page -- so the text is read instead. This spends the
            # request vision would have, so the scan still costs what the
            # quota reserved.
            if self._reader is not None and ingested.text.strip():
                return self._read_text(session, scan, ingested.text, record)

            empty = ProductIdentity()
            self._write(session, scan, Stage.VISION, StageStatus.SKIPPED, None)
            record(Stage.VISION, StageStatus.SKIPPED, "PDF text layer, no image to identify")
            return empty

        try:
            identity = self._vision.identify(ingested.image.data)
        except VisionError as exc:
            self._write(session, scan, Stage.VISION, StageStatus.FAILED, None, error=str(exc))
            record(Stage.VISION, StageStatus.FAILED, "Could not identify the product")
            raise ScanFailedError(f"Product identification failed: {exc}") from exc

        self._write(
            session, scan, Stage.VISION, StageStatus.SUCCEEDED, serde.identity_to_payload(identity)
        )
        record(
            Stage.VISION,
            StageStatus.SUCCEEDED,
            f"Identified {_identity_name(identity) or 'a product'}",
        )
        return identity

    def _read_text(
        self,
        session: Session,
        scan: Scan,
        text: str,
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ProductIdentity:
        """Identify the product from a quotation's text.

        Stored under the vision stage, because to everything downstream it is
        the identification step: a retry reuses it, and a failure here stops
        the scan for the same reason a vision failure does.
        """
        assert self._reader is not None

        try:
            identity = self._reader.identify(text)
        except VisionError as exc:
            self._write(session, scan, Stage.VISION, StageStatus.FAILED, None, error=str(exc))
            record(Stage.VISION, StageStatus.FAILED, "Could not read the product from the text")
            raise ScanFailedError(f"Reading the quotation failed: {exc}") from exc

        self._write(
            session, scan, Stage.VISION, StageStatus.SUCCEEDED, serde.identity_to_payload(identity)
        )
        named = _identity_name(identity)
        record(
            Stage.VISION,
            StageStatus.SUCCEEDED,
            f"Read {named} from the text" if named else "Read the text, found no product name",
        )
        return identity

    def _ocr_stage(
        self,
        session: Session,
        scan: Scan,
        ingested: IngestResult,
        record: Callable[[Stage, StageStatus, str], None],
    ) -> tuple[OcrResult, list[Barcode]]:
        """Read what is printed on the product.

        Never fatal. OCR adds precision -- a model number read off a label
        beats one inferred from a photograph -- but a scan without it still
        has the vision model's answer to search on.
        """
        barcodes = self._barcodes(ingested)

        cached = self._reuse(session, scan, Stage.OCR, serde.ocr_from_payload)
        if cached is not None:
            record(Stage.OCR, StageStatus.SKIPPED, "Already read")
            return cached, barcodes

        if ingested.pdf is not None and not ingested.needs_ocr:
            # The text layer already gave us everything, free and exact.
            result = OcrResult(text=ingested.text)
            self._write(session, scan, Stage.OCR, StageStatus.SKIPPED, serde.ocr_to_payload(result))
            record(Stage.OCR, StageStatus.SKIPPED, "PDF text layer read directly")
            return result, barcodes

        if self._ocr_engine is None or ingested.image is None:
            self._write(session, scan, Stage.OCR, StageStatus.SKIPPED, None)
            record(Stage.OCR, StageStatus.SKIPPED, "No text recognition available")
            return OcrResult(), barcodes

        try:
            result = extract_text(ingested.image.data, self._ocr_engine)
        except Exception as exc:
            logger.warning("OCR failed, continuing without it: %s", exc)
            self._write(session, scan, Stage.OCR, StageStatus.FAILED, None, error=str(exc))
            record(Stage.OCR, StageStatus.FAILED, "Could not read text, continuing")
            return OcrResult(), barcodes

        self._write(session, scan, Stage.OCR, StageStatus.SUCCEEDED, serde.ocr_to_payload(result))
        record(
            Stage.OCR,
            StageStatus.SUCCEEDED,
            f"Read {len(result.lines)} lines"
            + (f" and {len(barcodes)} barcode(s)" if barcodes else ""),
        )
        return result, barcodes

    def _barcodes(self, ingested: IngestResult) -> list[Barcode]:
        """Decode any barcode in the image.

        Worth its own attempt even when OCR is unavailable: a barcode turns
        matching from a judgement into a lookup, and it is the single
        highest-value signal the pipeline can find.
        """
        if ingested.image is None:
            return []

        try:
            return decode_barcodes(ingested.image.data)
        except Exception as exc:
            logger.info("barcode decode failed: %s", exc)
            return []

    def _extract_stage(
        self,
        session: Session,
        scan: Scan,
        identity: ProductIdentity,
        ocr: OcrResult,
        barcodes: list[Barcode],
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ProductQuery:
        cached = self._reuse(session, scan, Stage.EXTRACT, serde.query_from_payload)
        if cached is not None:
            record(Stage.EXTRACT, StageStatus.SKIPPED, "Already described")
            return cached

        query = fuse(identity, harvest_tokens(ocr.text), barcodes)
        self._write(
            session, scan, Stage.EXTRACT, StageStatus.SUCCEEDED, serde.query_to_payload(query)
        )

        described = query.display_name
        record(
            Stage.EXTRACT,
            StageStatus.SUCCEEDED,
            f"Looking for {described}" if described else "Could not describe the product",
        )
        return query

    def _search_stage(
        self,
        session: Session,
        scan: Scan,
        query: ProductQuery,
        record: Callable[[Stage, StageStatus, str], None],
    ) -> list[Listing]:
        cached = self._reuse(session, scan, Stage.SEARCH, serde.listings_from_payload)
        if cached is not None:
            record(Stage.SEARCH, StageStatus.SKIPPED, f"Reusing {len(cached)} listings")
            return cached

        outcome = self._search.run(query)

        if outcome.skipped:
            self._write(session, scan, Stage.SEARCH, StageStatus.SKIPPED, None)
            record(Stage.SEARCH, StageStatus.SKIPPED, "Needs confirmation before searching")
            raise ScanFailedError(
                "The product could not be identified confidently enough to search"
            )

        self._write(
            session,
            scan,
            Stage.SEARCH,
            StageStatus.SUCCEEDED,
            serde.listings_to_payload(outcome.listings),
        )
        record(
            Stage.SEARCH,
            StageStatus.SUCCEEDED,
            f"Found {len(outcome.listings)} listings across "
            f"{len(outcome.searched_stores) or 1} source(s)"
            + (f", {len(outcome.failures)} store(s) failed" if outcome.failures else ""),
        )
        return outcome.listings

    def _verdict_stage(
        self,
        session: Session,
        scan: Scan,
        query: ProductQuery,
        table: PriceTable,
        record: Callable[[Stage, StageStatus, str], None],
    ) -> Verdict:
        """Explain the table.

        Never fatal. The table is the product; the explanation is a help on
        top of it, and showing the numbers without prose beats failing a scan
        because the model provider was rate limited.
        """
        cached = self._reuse(session, scan, Stage.REASON, serde.verdict_from_payload)
        if cached is not None:
            record(Stage.REASON, StageStatus.SKIPPED, "Already explained")
            return cached

        if self._verdict is None or not table.has_prices:
            self._write(session, scan, Stage.REASON, StageStatus.SKIPPED, None)
            record(Stage.REASON, StageStatus.SKIPPED, "No priced listings to explain")
            return Verdict()

        described = query.display_name

        try:
            verdict = self._verdict.explain(described, table)
        except VerdictError as exc:
            logger.info("verdict unavailable: %s", exc)
            self._write(session, scan, Stage.REASON, StageStatus.FAILED, None, error=str(exc))
            record(Stage.REASON, StageStatus.FAILED, "No explanation available")
            return Verdict()

        self._write(
            session, scan, Stage.REASON, StageStatus.SUCCEEDED, serde.verdict_to_payload(verdict)
        )
        record(
            Stage.REASON,
            StageStatus.SUCCEEDED,
            "Explained the price difference" if verdict.is_grounded else "Explanation not usable",
        )
        return verdict

    # -- persistence --------------------------------------------------------

    def _store_upload(
        self,
        session: Session,
        user_id: UUID,
        ingested: IngestResult,
        data: bytes,
        filename: str | None,
    ) -> Upload:
        """Record the upload, and keep the original bytes.

        The original, not the normalised image: a retry re-runs ingest, and
        a HEIC or a PDF is worth more as an eval case than its JPEG.

        Never fatal. A scan whose original could not be kept still runs; it
        just cannot be retried without the file.
        """
        key = upload_key(user_id, ingested.sha256)
        mime_type = _original_mime_type(ingested)

        if self._store is not None:
            try:
                self._store.put(key, data, mime_type)
            except StorageError as exc:
                logger.warning("could not keep the original upload: %s", exc)

        upload = Upload(
            sha256=ingested.sha256,
            phash=ingested.perceptual_hash,
            mime_type=mime_type,
            byte_size=len(data),
            storage_key=key,
            original_filename=filename,
        )
        session.add(upload)
        session.flush()
        return upload

    def _reuse[T](
        self,
        session: Session,
        scan: Scan,
        stage: Stage,
        decode: Callable[[dict[str, Any]], T],
    ) -> T | None:
        """Read back what this stage produced last time, if it did.

        A payload that cannot be decoded counts as a miss rather than an
        error: redoing the work costs less than serving a mangled answer, and
        far less than failing a scan over a schema change.
        """
        row = session.execute(
            select(StageResult).where(StageResult.scan_id == scan.id, StageResult.stage == stage)
        ).scalar_one_or_none()

        if row is None or not row.is_reusable or row.payload is None:
            return None

        try:
            return decode(row.payload)
        except (serde.PayloadError, ValueError, TypeError, KeyError) as exc:
            logger.warning("stored %s payload unreadable, redoing the stage: %s", stage, exc)
            return None

    def _write(
        self,
        session: Session,
        scan: Scan,
        stage: Stage,
        status: StageStatus,
        payload: dict[str, Any] | None,
        *,
        error: str | None = None,
    ) -> None:
        row = session.execute(
            select(StageResult).where(StageResult.scan_id == scan.id, StageResult.stage == stage)
        ).scalar_one_or_none()

        if row is None:
            # attempts is a column default, applied at INSERT -- a row that
            # has not been flushed yet still holds None, and incrementing it
            # would fail on the first write of every stage.
            row = StageResult(
                scan_id=scan.id, stage=stage, started_at=datetime.now(UTC), attempts=0
            )
            session.add(row)

        row.status = status
        row.payload = payload
        row.error = error
        row.attempts += 1
        row.finished_at = datetime.now(UTC)
        session.flush()

    def _serve_from_cache(
        self,
        session: Session,
        upload: Upload,
        hit: CacheHit,
        events: list[StageEvent],
        record: Callable[[Stage, StageStatus, str], None],
    ) -> ScanReport:
        """Answer from an earlier scan of the same thing.

        The stored stage results are read rather than copied. Copying would
        double every payload and make the age of the answer ambiguous -- this
        scan points at the one that did the work, and that one carries the
        timestamp.
        """
        scan = Scan(
            upload_id=upload.id,
            status=ScanStatus.COMPLETE,
            cached_from_id=hit.scan_id,
            completed_at=datetime.now(UTC),
        )
        session.add(scan)
        session.flush()

        stored = {
            row.stage: row
            for row in session.execute(
                select(StageResult).where(StageResult.scan_id == hit.scan_id)
            )
            .scalars()
            .all()
        }

        query = _decode(stored.get(Stage.EXTRACT), serde.query_from_payload)
        listings = _decode(stored.get(Stage.SEARCH), serde.listings_from_payload) or []
        verdict = _decode(stored.get(Stage.REASON), serde.verdict_from_payload) or Verdict()

        outcome = match_all(query, listings) if query is not None else MatchOutcome()
        table = build_price_table(outcome)

        # Ingest already reported; repeating it here would show the step
        # twice in a progress list that is meant to read as a sequence.
        for stage in Stage:
            if stage is not Stage.INGEST:
                record(stage, StageStatus.SKIPPED, hit.reason)

        logger.info("scan %s answered from cache of %s", scan.id, hit.scan_id)

        return ScanReport(
            scan_id=scan.id,
            status=ScanStatus.COMPLETE,
            query=query,
            table=table,
            verdict=verdict,
            outcome=outcome,
            events=events,
            cached_from=hit,
        )


def _decode[T](row: StageResult | None, decode: Callable[[dict[str, Any]], T]) -> T | None:
    if row is None or row.payload is None or not row.is_reusable:
        return None
    try:
        return decode(row.payload)
    except (serde.PayloadError, ValueError, TypeError, KeyError):
        return None


def _identity_name(identity: ProductIdentity) -> str:
    """Brand and model for a progress line, without saying the brand twice.

    Vision models put the brand inside model_guess about half the time, and
    the progress list read "Identified Dell Dell Vostro 15 3520".
    """
    return ProductQuery(brand=identity.brand, model=identity.model_guess).display_name


_IMAGE_TYPES = {
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "HEIF": "image/heif",
    "GIF": "image/gif",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
}


def _original_mime_type(ingested: IngestResult) -> str:
    """What the uploaded file was, as detected from its bytes."""
    if ingested.pdf is not None:
        return "application/pdf"
    if ingested.image is not None:
        return _IMAGE_TYPES.get(ingested.image.source_format.upper(), "application/octet-stream")
    return "application/octet-stream"


def _ingest_detail(ingested: IngestResult) -> str:
    if ingested.pdf is not None:
        return "Read the PDF" + ("" if ingested.needs_ocr else " text layer")
    return "Prepared the image"
