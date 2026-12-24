"""Starting scans, watching them, and reading what they found."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from bhau.api.deps import DbDep, SettingsDep, UserDep
from bhau.api.progress import stream
from bhau.api.schemas import (
    AllowanceResponse,
    JobResponse,
    MeResponse,
    ScanResponse,
    ScanSummaryResponse,
    UsageResponse,
)
from bhau.core.models import Scan, ScanStatus, Stage, StageResult, Upload, User
from bhau.core.quota import QuotaLedger
from bhau.core.storage import BlobNotFoundError, BlobStore, StorageError
from bhau.extract.query import ProductQuery
from bhau.jobs.board import BoardUnavailableError, JobBoard
from bhau.jobs.runner import ScanJob, ScanRunner
from bhau.match.match import MatchOutcome, match_all
from bhau.observe.usage import summarise
from bhau.reason.stats import PriceTable, build_price_table
from bhau.reason.verdict import Verdict
from bhau.scan import serde

logger = logging.getLogger(__name__)

router = APIRouter(tags=["scans"])

# How many scans one account may have in flight at once.
#
# A scan holds a thread or a worker slot for most of a minute. Without a ceiling, a page that
# retries on error can start a dozen and leave the service unable to answer
# anything else -- and every one of them spends from the daily allowance.
MAX_CONCURRENT_SCANS = 3


@router.post("/scans", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
def start_scan(
    request: Request,
    user_id: UserDep,
    session: DbDep,
    config: SettingsDep,
    file: Annotated[UploadFile, File()],
) -> JobResponse:
    """Start a scan and return straight away.

    202 rather than 200: the answer does not exist yet. A scan takes the
    better part of a minute, and a request held open that long is one a proxy
    or a phone changing networks will drop -- taking the result with it, after
    the allowance has already been spent on it.
    """
    data = file.file.read(config.max_upload_bytes + 1)

    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That file is empty")

    if len(data) > config.max_upload_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Files are limited to {config.max_upload_bytes // (1024 * 1024)}MB. "
            f"A photo straight from a phone is usually well under that.",
        )

    board: JobBoard = request.app.state.jobs
    _refuse_if_busy(board, user_id)

    # Checked before starting the scan so the refusal is a clean answer to
    # this request rather than an event on a stream nobody is watching yet.
    allowance = QuotaLedger(session, limit=config.daily_request_limit).allowance(user_id)
    if not allowance.can_afford():
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You have used {allowance.spent} of {allowance.limit} model requests today. "
            f"The allowance resets at {allowance.resets_at:%H:%M} UTC.",
        )

    return _start(request, board, user_id, data, filename=file.filename)


@router.post(
    "/scans/{scan_id}/retry", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED
)
def retry_scan(request: Request, user_id: UserDep, session: DbDep, scan_id: UUID) -> JobResponse:
    """Try a scan that stopped early again, from its kept original.

    Every stage that finished is reused, so a retry costs only the model
    requests still outstanding -- none at all when the search was what
    failed.
    """
    scan = session.execute(select(Scan).where(Scan.id == scan_id)).scalar_one_or_none()
    if scan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such scan")

    if scan.status != ScanStatus.FAILED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only a scan that stopped early can be tried again"
        )

    data = _original(request, session, scan)
    if data is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The original file was not kept for this scan. Upload it again to rescan.",
        )

    board: JobBoard = request.app.state.jobs
    _refuse_if_busy(board, user_id)

    return _start(request, board, user_id, data, retry_of=scan_id)


_UNAVAILABLE = "Scans cannot be started right now. Try again in a minute."


def _refuse_if_busy(board: JobBoard, user_id: UUID) -> None:
    try:
        running = board.running_for(user_id)
    except BoardUnavailableError as exc:
        logger.error("job board unavailable: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE) from exc

    if running >= MAX_CONCURRENT_SCANS:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "You already have scans running. Wait for one to finish.",
        )


def _start(
    request: Request,
    board: JobBoard,
    user_id: UUID,
    data: bytes,
    *,
    filename: str | None = None,
    retry_of: UUID | None = None,
) -> JobResponse:
    """Open a job and hand the scan to the runner: a thread here, or the
    worker."""
    runner: ScanRunner = request.app.state.runner

    try:
        job_id = board.create(user_id)
    except BoardUnavailableError as exc:
        logger.error("job board unavailable: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE) from exc

    job = ScanJob(job_id=job_id, user_id=user_id, filename=filename, retry_of=retry_of)
    try:
        runner.submit(job, data)
    except Exception as exc:
        # Storage or the queue is down. Closing the job keeps it from
        # holding one of the user's scan slots until it ages out.
        logger.exception("could not start scan job %s", job_id)
        board.finish(job_id, error="The scan could not be started")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE) from exc

    return JobResponse(job_id=job_id, events_url=f"/scans/jobs/{job_id}/events")


def _upload_of(session: Session, scan: Scan) -> Upload | None:
    return session.execute(select(Upload).where(Upload.id == scan.upload_id)).scalar_one_or_none()


def _original(request: Request, session: Session, scan: Scan) -> bytes | None:
    """The scan's original upload, if it was kept and can be read."""
    store: BlobStore | None = getattr(request.app.state, "store", None)
    upload = _upload_of(session, scan)
    if store is None or upload is None:
        return None
    try:
        return store.get(upload.storage_key)
    except BlobNotFoundError:
        return None
    except StorageError as exc:
        logger.warning("could not read the original of scan %s: %s", scan.id, exc)
        return None


def _original_kept(request: Request, session: Session, scan: Scan) -> bool:
    store: BlobStore | None = getattr(request.app.state, "store", None)
    upload = _upload_of(session, scan)
    if store is None or upload is None:
        return False
    try:
        return store.exists(upload.storage_key)
    except StorageError as exc:
        logger.warning("could not check the original of scan %s: %s", scan.id, exc)
        return False


@router.get("/scans/jobs/{job_id}/events")
def scan_events(
    request: Request,
    job_id: UUID,
    user_id: UserDep,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Stage-by-stage progress, as server-sent events.

    SSE rather than a websocket: this is one-way, and a websocket would add a
    protocol for the sake of a feature nothing here needs.

    A client that lost its connection sends the id of the last event it saw
    as ``Last-Event-ID`` and gets only what came after.
    """
    board: JobBoard = request.app.state.jobs
    try:
        owned = board.owns(job_id, user_id)
    except BoardUnavailableError as exc:
        logger.error("job board unavailable: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _UNAVAILABLE) from exc

    if not owned:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such scan in progress")

    return StreamingResponse(
        stream(board, job_id, after=last_event_id or None),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Without this, nginx buffers the whole response and the progress
            # arrives all at once when the scan has already finished.
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/scans", response_model=list[ScanSummaryResponse])
def list_scans(session: DbDep, limit: int = 20) -> list[ScanSummaryResponse]:
    """Recent scans, newest first.

    The session is scoped, so this returns the caller's scans without saying
    so anywhere in the query.
    """
    scans = (
        session.execute(select(Scan).order_by(Scan.created_at.desc()).limit(min(limit, 100)))
        .scalars()
        .all()
    )

    summaries = []
    for scan in scans:
        query, table, _ = _rebuild(session, scan)
        summaries.append(ScanSummaryResponse.of(scan, _product_name(query), table.summary))

    return summaries


@router.get("/scans/{scan_id}", response_model=ScanResponse)
def get_scan(request: Request, session: DbDep, scan_id: UUID) -> ScanResponse:
    """One scan, rebuilt from what its stages stored.

    The comparison is recomputed from the stored query and listings rather
    than stored as a table. Matching and the statistics are local and cost
    nothing, so keeping a second copy of the answer would buy nothing and
    leave two things to keep in step.
    """
    scan = session.execute(select(Scan).where(Scan.id == scan_id)).scalar_one_or_none()
    if scan is None:
        # A scoped session cannot see another user's scan, so "not yours" and
        # "does not exist" arrive here identically -- and are answered
        # identically, which is what stops the id being probed.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such scan")

    query, table, verdict = _rebuild(session, scan)

    return ScanResponse.of(
        scan.id,
        product=_product_name(query),
        status=scan.status,
        observed_at=scan.created_at,
        table=table,
        verdict=verdict,
        quoted_npr=min(query.observed_prices_npr) if query and query.observed_prices_npr else None,
        cached_reason="Answered from an earlier scan of the same thing"
        if scan.was_cached
        else None,
        failure_reason=scan.failure_reason,
        can_retry=scan.status == ScanStatus.FAILED and _original_kept(request, session, scan),
    )


@router.get("/me", response_model=MeResponse)
def me(session: DbDep, user_id: UserDep) -> MeResponse:
    """The signed-in account, for the account menu.

    Only what the menu shows. The password hash never leaves the database,
    and neither does anything the interface has no use for.
    """
    user = session.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None:
        # A live session for a deleted account: treat it as signed out.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    return MeResponse(email=user.email, display_name=user.display_name)


@router.get("/me/allowance", response_model=AllowanceResponse)
def my_allowance(session: DbDep, user_id: UserDep, config: SettingsDep) -> AllowanceResponse:
    """What is left of today's model requests."""
    ledger = QuotaLedger(session, limit=config.daily_request_limit)
    return AllowanceResponse.of(ledger.allowance(user_id))


@router.get("/me/usage", response_model=UsageResponse)
def my_usage(
    session: DbDep,
    user_id: UserDep,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> UsageResponse:
    """What the signed-in user's model calls cost, by stage and model.

    The session is scoped, so only this user's calls are read.
    """
    return UsageResponse.of(summarise(session, days=days), days)


def _stage_rows(session: Session, scan_id: UUID) -> dict[Stage, StageResult]:
    rows = (
        session.execute(select(StageResult).where(StageResult.scan_id == scan_id)).scalars().all()
    )
    return {row.stage: row for row in rows}


def _decoded[T](row: StageResult | None, decode: Callable[[dict[str, Any]], T]) -> T | None:
    """Read one stage's stored output, treating anything unreadable as absent.

    A scan written before a schema change should render as much of itself as
    it still can, rather than 500 because one payload moved on.
    """
    if row is None or row.payload is None or not row.is_reusable:
        return None

    try:
        return decode(row.payload)
    except (serde.PayloadError, ValueError, TypeError, KeyError):
        logger.warning("stored payload for %s is unreadable", row.stage)
        return None


def _product_name(query: ProductQuery | None) -> str:
    if query is None:
        return "Unidentified product"
    return query.display_name or "Unidentified product"


def _rebuild(session: Session, scan: Scan) -> tuple[ProductQuery | None, PriceTable, Verdict]:
    """Recompute a scan's comparison from what its stages stored.

    A cached scan reads the stages of the one that did the work, which is why
    nothing is copied when the cache hits.

    The table is rebuilt rather than stored. Matching and the statistics are
    local and cost nothing, so a second copy of the answer would buy nothing
    and leave two things to keep in step.
    """
    stored = _stage_rows(session, scan.cached_from_id or scan.id)

    query = _decoded(stored.get(Stage.EXTRACT), serde.query_from_payload)
    listings = _decoded(stored.get(Stage.SEARCH), serde.listings_from_payload) or []
    verdict = _decoded(stored.get(Stage.REASON), serde.verdict_from_payload) or Verdict()

    outcome = match_all(query, listings) if query is not None else MatchOutcome()
    return query, build_price_table(outcome), verdict
