"""Spending the daily model allowance deliberately.

Every model request costs money, and one careless retry loop or one abusive
account can spend a great deal of it. Each user gets a daily number of
requests, and two things make that limit dependable:

**A reservation is taken before the call, not after.** Counting afterwards
means a crash between the request and the write loses the count, and a user
who reloads a failing page spends the allowance repeatedly while the ledger
says they spent nothing.

**Running out is an ordinary answer.** :class:`QuotaExceededError` carries when the
allowance resets, because "try again tomorrow" is actionable and "service
unavailable" is not.

Per-user accounting, not per-key, so one user cannot spend the shared key out
from under everybody else. A user bringing their own key is checked against
their own limit instead -- that is what makes BYO-key worth offering.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import QuotaUsage
from .scoping import owner_of

logger = logging.getLogger(__name__)

# Requests per user per day unless BHAU_DAILY_REQUEST_LIMIT says otherwise.
# About fifty scans: enough for real use, small enough that a leaked account
# cannot run up a large bill.
DEFAULT_DAILY_REQUESTS = 100

# How many requests one scan may spend: one vision call, one verdict call.
# OCR, matching and the statistics are local and cost nothing.
REQUESTS_PER_SCAN = 2


class QuotaError(RuntimeError):
    """Base class for allowance failures."""


class QuotaExceededError(QuotaError):
    """The user has spent their allowance for the day."""

    def __init__(self, spent: int, limit: int, resets_at: datetime) -> None:
        super().__init__(
            f"Daily limit reached: {spent} of {limit} model requests used. "
            f"Resets at {resets_at:%Y-%m-%d %H:%M} UTC."
        )
        self.spent = spent
        self.limit = limit
        self.resets_at = resets_at


@dataclass(frozen=True, slots=True)
class Allowance:
    """What a user has left today."""

    spent: int
    limit: int
    day: date

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.spent)

    @property
    def resets_at(self) -> datetime:
        """Midnight UTC, when OpenRouter's day rolls over.

        UTC rather than Nepal time on purpose: the limit is enforced by
        somebody else's clock, and showing a local reset time that does not
        match when the service actually frees up would be a lie told
        helpfully.
        """
        return datetime.combine(self.day, time.min, tzinfo=UTC) + timedelta(days=1)

    @property
    def is_exhausted(self) -> bool:
        return self.remaining <= 0

    def can_afford(self, requests: int = REQUESTS_PER_SCAN) -> bool:
        return self.remaining >= requests


def today_utc() -> date:
    """The day the allowance is counted against.

    UTC, so the reset is one fixed moment that the server and every user's
    dashboard agree on, whatever time zone the server happens to run in.
    """
    return datetime.now(UTC).date()


class QuotaLedger:
    """Reads and spends one user's daily allowance.

    Takes a session rather than a factory: a reservation has to commit in the
    same transaction as whatever it is protecting, or a rollback elsewhere
    silently refunds requests that were really spent.
    """

    def __init__(self, session: Session, *, limit: int = DEFAULT_DAILY_REQUESTS) -> None:
        self._session = session
        self._limit = limit

    def allowance(self, user_id: UUID | None = None, *, day: date | None = None) -> Allowance:
        """What is left today, without spending any of it."""
        when = day or today_utc()
        row = self._row(user_id, when)
        return Allowance(spent=row.model_requests if row else 0, limit=self._limit, day=when)

    def reserve(self, requests: int = REQUESTS_PER_SCAN, user_id: UUID | None = None) -> Allowance:
        """Claim requests up front, before any of them are made.

        Raises:
            QuotaExceededError: the user cannot afford this many today. The caller
                should decline the scan rather than start one it cannot
                finish -- a scan that stops after the vision call has spent a
                request and produced nothing.
        """
        when = today_utc()
        owner = self._owner(user_id)
        row = self._row(owner, when)

        spent = row.model_requests if row else 0
        if spent + requests > self._limit:
            allowance = Allowance(spent=spent, limit=self._limit, day=when)
            raise QuotaExceededError(spent, self._limit, allowance.resets_at)

        if row is None:
            row = QuotaUsage(user_id=owner, day=when, model_requests=0, scans_started=0)
            self._session.add(row)

        row.model_requests += requests
        row.scans_started += 1
        self._session.flush()

        logger.info(
            "reserved %d requests for %s: %d of %d used today",
            requests,
            owner,
            row.model_requests,
            self._limit,
        )
        return Allowance(spent=row.model_requests, limit=self._limit, day=when)

    def refund(self, requests: int, user_id: UUID | None = None) -> Allowance:
        """Give back requests that were reserved but never made.

        A scan answered from cache after its reservation, or one declined
        before the first call. Never for a *failed* request -- a call that
        reached OpenRouter and errored has been counted upstream whatever
        happened to the answer, and refunding it here would let a user retry
        a failing scan without limit.
        """
        when = today_utc()
        owner = self._owner(user_id)
        row = self._row(owner, when)

        if row is None:
            logger.warning("refund of %d requests for %s with nothing spent", requests, owner)
            return Allowance(spent=0, limit=self._limit, day=when)

        row.model_requests = max(0, row.model_requests - requests)
        self._session.flush()
        return Allowance(spent=row.model_requests, limit=self._limit, day=when)

    def _owner(self, user_id: UUID | None) -> UUID:
        resolved = user_id or owner_of(self._session)
        if resolved is None:
            raise QuotaError(
                "Quota needs a user: pass user_id, or use a session opened with owned_session()"
            )
        return resolved

    def _row(self, user_id: UUID | None, day: date) -> QuotaUsage | None:
        owner = self._owner(user_id)
        return self._session.execute(
            select(QuotaUsage).where(QuotaUsage.user_id == owner, QuotaUsage.day == day)
        ).scalar_one_or_none()
