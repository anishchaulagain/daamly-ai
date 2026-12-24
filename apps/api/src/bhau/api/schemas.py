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

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_serializer

from bhau.core.models import ModelCallOutcome, Scan, ScanStatus
from bhau.core.quota import Allowance
from bhau.match.match import MatchVerdict
from bhau.observe.usage import UsageReport
from bhau.reason.drivers import DriverEvidence, PriceDriver
from bhau.reason.stats import PricedRow, PriceSummary, PriceTable
from bhau.reason.verdict import Verdict, row_id
from bhau.search.listing import Condition


def _utc(moment: datetime) -> datetime:
    """Stamp a naive timestamp as UTC.

    Postgres hands back aware datetimes and SQLite does not, so without this
    the same row serialises with a timezone in production and without one in
    a test -- and a browser reading a bare timestamp assumes its own
    timezone. In Kathmandu that is UTC+05:45, so a scan from a moment ago
    renders as nearly six hours old.

    Everything stored is UTC, so attaching it is a statement of fact rather
    than a conversion.
    """
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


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

    @field_serializer("expires_at")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)


class MeResponse(Camel):
    """Who is signed in, for the account menu."""

    email: str
    display_name: str | None = None


class UsageTotalsResponse(Camel):
    calls: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    unpriced_calls: int
    """Successful calls left out of ``cost_usd`` because their model has no
    known price."""


class UsageGroupResponse(Camel):
    """Calls for one stage on one model."""

    stage: str
    provider: str
    model: str
    calls: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    p50_ms: int
    p95_ms: int


class UsageFailureResponse(Camel):
    at: datetime
    stage: str
    model: str
    outcome: ModelCallOutcome
    error: str | None

    @field_serializer("at")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)


class UsageResponse(Camel):
    """The signed-in user's model calls over a period."""

    days: int
    since: datetime
    totals: UsageTotalsResponse
    groups: list[UsageGroupResponse]
    recent_failures: list[UsageFailureResponse]

    @field_serializer("since")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)

    @classmethod
    def of(cls, report: UsageReport, days: int) -> UsageResponse:
        totals = report.totals
        return cls(
            days=days,
            since=report.since,
            totals=UsageTotalsResponse(
                calls=totals.calls,
                failures=totals.failures,
                input_tokens=totals.input_tokens,
                output_tokens=totals.output_tokens,
                cost_usd=totals.cost_usd,
                unpriced_calls=totals.unpriced_calls,
            ),
            groups=[
                UsageGroupResponse(
                    stage=group.stage,
                    provider=group.provider,
                    model=group.model,
                    calls=group.calls,
                    failures=group.failures,
                    input_tokens=group.input_tokens,
                    output_tokens=group.output_tokens,
                    cost_usd=group.cost_usd,
                    p50_ms=group.p50_ms,
                    p95_ms=group.p95_ms,
                )
                for group in report.groups
            ],
            recent_failures=[
                UsageFailureResponse(
                    at=call.created_at,
                    stage=call.stage,
                    model=call.model,
                    outcome=call.outcome,
                    error=call.error,
                )
                for call in report.recent_failures
            ],
        )


class AllowanceResponse(Camel):
    spent: int
    limit: int
    remaining: int
    resets_at: datetime

    @field_serializer("resets_at")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)

    @classmethod
    def of(cls, allowance: Allowance) -> AllowanceResponse:
        return cls(
            spent=allowance.spent,
            limit=allowance.limit,
            remaining=allowance.remaining,
            resets_at=allowance.resets_at,
        )


class DriverResponse(Camel):
    driver: PriceDriver
    quote: str

    @classmethod
    def of(cls, evidence: DriverEvidence) -> DriverResponse:
        return cls(driver=evidence.driver, quote=evidence.quote)


class RowResponse(Camel):
    id: str
    store: str
    title: str
    url: str
    landed_npr: int
    delta_vs_best_npr: int
    condition: Condition
    shipping_known: bool
    is_outlier: bool
    match_verdict: MatchVerdict
    match_confidence: float
    match_reasons: list[str]
    drivers: list[DriverResponse]

    @classmethod
    def of(cls, row: PricedRow) -> RowResponse:
        return cls(
            # The same function the verdict stage cites by, so a citation
            # resolves to a row the dashboard can highlight. Two
            # implementations of one rule would drift the first time either
            # changed.
            id=row_id(row),
            store=row.listing.store,
            title=row.listing.title,
            url=row.listing.url,
            landed_npr=row.landed_npr,
            delta_vs_best_npr=row.delta_vs_best_npr,
            condition=row.listing.condition,
            shipping_known=row.shipping_known,
            is_outlier=row.is_outlier,
            match_verdict=row.match.verdict,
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
    status: ScanStatus
    observed_at: datetime
    summary: SummaryResponse
    cached_reason: str | None = None

    @field_serializer("observed_at")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)

    @classmethod
    def of(cls, scan: Scan, product: str, summary: PriceSummary) -> ScanSummaryResponse:
        return cls(
            id=scan.id,
            product=product,
            status=scan.status,
            observed_at=scan.created_at,
            summary=SummaryResponse.of(summary),
            cached_reason="Answered from an earlier scan" if scan.was_cached else None,
        )


class ScanResponse(Camel):
    """One scan, whole."""

    id: UUID
    product: str
    status: ScanStatus
    observed_at: datetime
    quoted_npr: int | None
    """What the upload itself said the price was, when it was a quotation.
    Never one of the listings -- it is the number the comparison judges."""

    rows: list[RowResponse]
    used_rows: list[RowResponse]
    variant_rows: list[RowResponse]
    social_rows: list[RowResponse]
    """Facebook, Instagram and TikTok posts. Kept out of the comparison."""

    undisclosed_count: int
    summary: SummaryResponse
    used_summary: SummaryResponse
    verdict: VerdictResponse
    shipping_incomplete: bool
    cached_reason: str | None = None
    failure_reason: str | None = None
    can_retry: bool = False
    """The scan stopped early and its original upload was kept, so it can be
    tried again without the file."""

    @field_serializer("observed_at")
    def _as_utc(self, moment: datetime) -> datetime:
        return _utc(moment)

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
        can_retry: bool = False,
    ) -> ScanResponse:
        return cls(
            id=scan_id,
            product=product,
            status=status,
            observed_at=observed_at,
            quoted_npr=quoted_npr,
            rows=[RowResponse.of(row) for row in table.rows],
            used_rows=[RowResponse.of(row) for row in table.used_rows],
            variant_rows=[RowResponse.of(row) for row in table.variant_rows],
            social_rows=[RowResponse.of(row) for row in table.social_rows],
            undisclosed_count=len(table.undisclosed_rows),
            summary=SummaryResponse.of(table.summary),
            used_summary=SummaryResponse.of(table.used_summary),
            verdict=VerdictResponse.of(verdict),
            shipping_incomplete=table.shipping_incomplete,
            cached_reason=cached_reason,
            failure_reason=failure_reason,
            can_retry=can_retry,
        )


class JobResponse(Camel):
    """A scan that has started.

    Returned immediately rather than after the scan finishes: it takes the
    better part of a minute, and a request held open that long is one a proxy
    or a phone switching networks will drop.
    """

    job_id: UUID
    events_url: str
