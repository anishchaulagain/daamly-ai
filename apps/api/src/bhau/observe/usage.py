"""Summarising recorded model calls for the usage page.

Computed in Python from the rows rather than in SQL. A user's calls over a
few weeks are hundreds of rows, percentiles are awkward to express portably
across Postgres and the SQLite the tests run on, and one readable function
beats two dialects of aggregate.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from bhau.core.models import ModelCall, ModelCallOutcome

RECENT_FAILURES = 10


@dataclass(frozen=True, slots=True)
class UsageGroup:
    stage: str
    provider: str
    model: str
    calls: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    """``None`` when none of this group's calls had a known price."""
    p50_ms: int
    p95_ms: int


@dataclass(frozen=True, slots=True)
class UsageTotals:
    calls: int = 0
    failures: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    unpriced_calls: int = 0
    """Successful calls whose model had no known price, so ``cost_usd``
    leaves them out. Shown, so the total is not mistaken for complete."""


@dataclass(frozen=True, slots=True)
class UsageReport:
    since: datetime
    totals: UsageTotals
    groups: list[UsageGroup] = field(default_factory=list)
    recent_failures: list[ModelCall] = field(default_factory=list)


def percentile(values: Sequence[int], fraction: float) -> int:
    """Nearest-rank percentile. 0 for no values."""
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(math.ceil(fraction * len(ordered)), 1)
    return ordered[rank - 1]


def summarise(session: Session, *, days: int, now: datetime | None = None) -> UsageReport:
    """The calls of the last ``days`` days, on a session scoped to one user."""
    since = (now or datetime.now(UTC)) - timedelta(days=days)
    calls = (
        session.execute(
            select(ModelCall).where(ModelCall.created_at >= since).order_by(ModelCall.created_at)
        )
        .scalars()
        .all()
    )

    by_group: dict[tuple[str, str, str], list[ModelCall]] = defaultdict(list)
    for call in calls:
        by_group[(call.stage, call.provider, call.model)].append(call)

    groups = [_group(key, members) for key, members in by_group.items()]
    groups.sort(key=lambda group: (-group.calls, group.stage, group.model))

    failed = [call for call in calls if call.outcome is not ModelCallOutcome.OK]
    succeeded = [call for call in calls if call.outcome is ModelCallOutcome.OK]

    totals = UsageTotals(
        calls=len(calls),
        failures=len(failed),
        input_tokens=sum(call.input_tokens for call in calls),
        output_tokens=sum(call.output_tokens for call in calls),
        cost_usd=round(sum(call.cost_usd or 0.0 for call in calls), 6),
        unpriced_calls=sum(1 for call in succeeded if call.cost_usd is None),
    )

    return UsageReport(
        since=since,
        totals=totals,
        groups=groups,
        recent_failures=list(reversed(failed))[:RECENT_FAILURES],
    )


def _group(key: tuple[str, str, str], members: list[ModelCall]) -> UsageGroup:
    stage, provider, model = key
    priced = [call.cost_usd for call in members if call.cost_usd is not None]
    # Latency of calls that answered. A failure's latency is how long it took
    # to give up, which says nothing about how fast the model is.
    answered = [call.latency_ms for call in members if call.outcome is ModelCallOutcome.OK]

    return UsageGroup(
        stage=stage,
        provider=provider,
        model=model,
        calls=len(members),
        failures=sum(1 for call in members if call.outcome is not ModelCallOutcome.OK),
        input_tokens=sum(call.input_tokens for call in members),
        output_tokens=sum(call.output_tokens for call in members),
        cost_usd=round(sum(priced), 6) if priced else None,
        p50_ms=percentile(answered, 0.5),
        p95_ms=percentile(answered, 0.95),
    )
