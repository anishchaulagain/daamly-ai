"""What the API sends and receives.

Separate from the domain dataclasses on purpose. ``PricedRow`` and ``Match``
are shaped for the stage that produces them; these are shaped for the screen
that renders them, and the two should be free to move apart. A field renamed
in matching should not silently change the API, and a field the dashboard
stops showing should not have to stay in the pipeline.

Field names are camelCase because the consumer is TypeScript, and a client
that has to rename every field on the way in is a client with somewhere to
introduce a bug.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from bhau.core.models import Scan, ScanStatus
from bhau.core.quota import Allowance
from bhau.reason.drivers import DriverEvidence
from bhau.reason.stats import PricedRow, PriceSummary, PriceTable
from bhau.reason.verdict import Verdict


class Camel(BaseModel):
    """Serialises snake_case attributes as camelCase JSON."""

    model_config = ConfigDict(
        alias_generator=lambda name: (
            name.split("_")[0] + "".join(part.title() for part in name.split("_")[1:])
        ),
        populate_by_name=True,
    )


# --- requests --------------------------------------------------------------


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    """Ten characters minimum, no composition rules.

    Length is the property that makes a password hard to guess; requiring a
    symbol and a digit mostly produces Password1! and a sticky note.
    """

    display_name: str | None = Field(default=None, max_length=100)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


# --- responses -------------------------------------------------------------


class SessionResponse(Camel):
    token: str
    expires_at: datetime


class AllowanceResponse(Camel):
    spent: int
    limit: int
    remaining: int
    resets_at: datetime

    @classmethod
    def of(cls, allowance: Allowance) -> AllowanceResponse:
        return cls(
            spent=allowance.spent,
            limit=allowance.limit,
            remaining=allowance.remaining,
            resets_at=allowance.resets_at,
        )


class DriverResponse(Camel):
    driver: str
    quote: str

    @classmethod
    def of(cls, evidence: DriverEvidence) -> DriverResponse:
        return cls(driver=evidence.driver.value, quote=evidence.quote)


class RowResponse(Camel):
    id: str
    store: str
    title: str
    url: str
    landed_npr: int
    delta_vs_best_npr: int
    condition: str
    shipping_known: bool
    is_outlier: bool
    match_verdict: str
    match_confidence: float
    match_reasons: list[str]
    drivers: list[DriverResponse]

    @classmethod
    def of(cls, row: PricedRow) -> RowResponse:
        return cls(
            # The last path segment, which is what the verdict stage cites.
            # Using the URL itself would put a link in every citation and
            # invite the model to reason about the domain in it.
            id=row.listing.url.rsplit("/", 1)[-1][:40] or row.listing.store,
            store=row.listing.store,
            title=row.listing.title,
            url=row.listing.url,
            landed_npr=row.landed_npr,
            delta_vs_best_npr=row.delta_vs_best_npr,
            condition=row.listing.condition.value,
            shipping_known=row.shipping_known,
            is_outlier=row.is_outlier,
            match_verdict=row.match.verdict.value,
            match_confidence=row.match.confidence,
            match_reasons=list(row.match.reasons),
            drivers=[DriverResponse.of(found) for found in row.drivers],
        )


class SummaryResponse(Camel):
    count: int
    low_npr: int | None
    median_npr: int | None
    high_npr: int | None
    spread_pct: float | None

    @classmethod
    def of(cls, summary: PriceSummary) -> SummaryResponse:
        return cls(
            count=summary.count,
            low_npr=summary.low_npr,
            median_npr=summary.median_npr,
            high_npr=summary.high_npr,
            spread_pct=summary.spread_pct,
        )


class VerdictResponse(Camel):
    recommendation: str
    spread_explanation: str
    caveats: list[str]
    cites: list[str]
    model_used: str | None
    is_grounded: bool
    """False when the model cited a listing that does not exist, or cited
    none at all. The dashboard shows the table without the prose rather than
    repeating a claim nothing supports."""

    @classmethod
    def of(cls, verdict: Verdict) -> VerdictResponse:
        return cls(
            recommendation=verdict.recommendation,
            spread_explanation=verdict.spread_explanation,
            caveats=list(verdict.caveats),
            cites=list(verdict.cites),
            model_used=verdict.model_used,
            is_grounded=verdict.is_grounded,
        )


class ScanSummaryResponse(Camel):
    """One line of the scan list."""

    id: UUID
    product: str
    status: str
    observed_at: datetime
    summary: SummaryResponse
    cached_reason: str | None = None

    @classmethod
    def of(cls, scan: Scan, product: str, summary: PriceSummary) -> ScanSummaryResponse:
        return cls(
            id=scan.id,
            product=product,
            status=scan.status.value,
            observed_at=scan.created_at,
            summary=SummaryResponse.of(summary),
            cached_reason="Answered from an earlier scan" if scan.was_cached else None,
        )


class ScanResponse(Camel):
    """One scan, whole."""

    id: UUID
    product: str
    status: str
    observed_at: datetime
    quoted_npr: int | None
    """What the upload itself said the price was, when it was a quotation.
    Never one of the listings -- it is the number the comparison judges."""

    rows: list[RowResponse]
    used_rows: list[RowResponse]
    variant_rows: list[RowResponse]
    undisclosed_count: int
    summary: SummaryResponse
    used_summary: SummaryResponse
    verdict: VerdictResponse
    shipping_incomplete: bool
    cached_reason: str | None = None
    failure_reason: str | None = None

    @classmethod
    def of(
        cls,
        scan_id: UUID,
        *,
        product: str,
        status: ScanStatus,
        observed_at: datetime,
        table: PriceTable,
        verdict: Verdict,
        quoted_npr: int | None = None,
        cached_reason: str | None = None,
        failure_reason: str | None = None,
    ) -> ScanResponse:
        return cls(
            id=scan_id,
            product=product,
            status=status.value,
            observed_at=observed_at,
            quoted_npr=quoted_npr,
            rows=[RowResponse.of(row) for row in table.rows],
            used_rows=[RowResponse.of(row) for row in table.used_rows],
            variant_rows=[RowResponse.of(row) for row in table.variant_rows],
            undisclosed_count=len(table.undisclosed_rows),
            summary=SummaryResponse.of(table.summary),
            used_summary=SummaryResponse.of(table.used_summary),
            verdict=VerdictResponse.of(verdict),
            shipping_incomplete=table.shipping_incomplete,
            cached_reason=cached_reason,
            failure_reason=failure_reason,
        )


class JobResponse(Camel):
    """A scan that has started.

    Returned immediately rather than after the scan finishes: it takes the
    better part of a minute, and a request held open that long is one a proxy
    or a phone switching networks will drop.
    """

    job_id: UUID
    events_url: str
