"""Seam: QuotaLedger.

What this catches: whether the daily allowance is spent deliberately. Fifty
requests a day is roughly twenty-five scans, so the failure that matters is
not an off-by-one -- it is any path that spends a request without recording
it, because that path empties the allowance while the ledger reports it
untouched.

What this misses: whether OpenRouter agrees with our count. It is their limit
and their clock; this is a local estimate kept deliberately conservative.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from bhau.core.models import QuotaUsage
from bhau.core.quota import (
    FREE_TIER_DAILY_REQUESTS,
    REQUESTS_PER_SCAN,
    Allowance,
    QuotaError,
    QuotaExceededError,
    QuotaLedger,
)
from bhau.core.scoping import owned_session, unscoped_session
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


class TestReserving:
    def test_a_fresh_user_has_the_whole_allowance(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            allowance = QuotaLedger(session).allowance()

        assert allowance.spent == 0
        assert allowance.remaining == FREE_TIER_DAILY_REQUESTS

    def test_reserving_spends_before_the_call_is_made(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Counting afterwards loses the count whenever the process dies
        between the request and the write -- and a user reloading a failing
        page spends the allowance repeatedly while the ledger says nothing
        was spent."""
        with owned_session(factory, alice) as session:
            QuotaLedger(session).reserve()

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == REQUESTS_PER_SCAN

    def test_reservations_accumulate_across_sessions(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        for _ in range(3):
            with owned_session(factory, alice) as session:
                QuotaLedger(session).reserve()

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == 3 * REQUESTS_PER_SCAN

    def test_running_out_is_refused_before_any_request_is_spent(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A scan that stops after the vision call has spent a request and
        produced nothing, so the decision has to come first."""
        with owned_session(factory, alice) as session:
            ledger = QuotaLedger(session, limit=4)
            ledger.reserve(4)

            with pytest.raises(QuotaExceededError):
                ledger.reserve(1)

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == 4

    def test_a_partial_affordance_is_still_a_refusal(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """One request left is not enough for a scan that needs two. Starting
        anyway spends the last one and returns nothing."""
        with owned_session(factory, alice) as session:
            ledger = QuotaLedger(session, limit=3)
            ledger.reserve(2)

            with pytest.raises(QuotaExceededError):
                ledger.reserve(2)

    def test_the_refusal_says_when_it_resets(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """'Try again tomorrow' is actionable; 'service unavailable' is
        not."""
        with owned_session(factory, alice) as session:
            ledger = QuotaLedger(session, limit=1)
            ledger.reserve(1)

            with pytest.raises(QuotaExceededError) as raised:
                ledger.reserve(1)

        assert raised.value.resets_at > datetime.now(UTC)
        assert raised.value.limit == 1

    def test_scans_started_is_counted_separately_from_requests(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Two numbers answer two questions: how close to the cap, and how
        much work the user actually got done."""
        with owned_session(factory, alice) as session:
            QuotaLedger(session).reserve()
            QuotaLedger(session).reserve()

        with owned_session(factory, alice) as session:
            row = session.execute(select(QuotaUsage)).scalars().one()

        assert row.scans_started == 2
        assert row.model_requests == 2 * REQUESTS_PER_SCAN


class TestIsolationBetweenUsers:
    def test_one_user_cannot_spend_anothers_allowance(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        """Per-user rather than per-key accounting, so one heavy user cannot
        take the shared key down for everybody."""
        with owned_session(factory, alice) as session:
            QuotaLedger(session, limit=4).reserve(4)

        with owned_session(factory, bob) as session:
            allowance = QuotaLedger(session, limit=4).allowance()

        assert allowance.spent == 0
        assert allowance.remaining == 4

    def test_a_session_with_no_owner_must_name_the_user(
        self, factory: sessionmaker[Session]
    ) -> None:
        """Rather than silently charging nobody, which is a free scan."""
        with unscoped_session(factory) as session, pytest.raises(QuotaError):
            QuotaLedger(session).reserve()


class TestRefunds:
    def test_a_reservation_can_be_given_back(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """A scan answered from cache after reserving should not be charged
        for calls it never made."""
        with owned_session(factory, alice) as session:
            ledger = QuotaLedger(session)
            ledger.reserve(2)
            ledger.refund(2)

        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).allowance().spent == 0

    def test_a_refund_cannot_push_the_count_below_zero(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """Otherwise a double refund mints allowance out of nothing."""
        with owned_session(factory, alice) as session:
            ledger = QuotaLedger(session)
            ledger.reserve(2)
            ledger.refund(2)
            allowance = ledger.refund(2)

        assert allowance.spent == 0

    def test_refunding_with_nothing_spent_is_not_an_error(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            assert QuotaLedger(session).refund(2).spent == 0


class TestAllowance:
    def test_remaining_never_goes_negative(self) -> None:
        """A limit lowered after the fact -- a tier change, a config edit --
        should read as 'nothing left', not as a negative budget some caller
        compares against zero and passes."""
        allowance = Allowance(spent=60, limit=50, day=date(2026, 12, 13))

        assert allowance.remaining == 0
        assert allowance.is_exhausted

    def test_affordability_is_asked_in_whole_scans(self) -> None:
        allowance = Allowance(spent=49, limit=50, day=date(2026, 12, 13))

        assert not allowance.can_afford(REQUESTS_PER_SCAN)
        assert allowance.can_afford(1)

    def test_the_reset_is_the_next_utc_midnight(self) -> None:
        """UTC because that is the clock the upstream limit resets on. A
        Nepali day starts 18:15 UTC the previous evening, so a local reset
        time would free up six hours early and then fail every request."""
        allowance = Allowance(spent=0, limit=50, day=date(2026, 12, 13))

        assert allowance.resets_at == datetime(2026, 12, 14, tzinfo=UTC)

    def test_a_day_is_counted_separately_from_the_next(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        """The limit that binds is a daily one; a running total could not
        express it."""
        with owned_session(factory, alice) as session:
            session.add(QuotaUsage(day=date(2026, 12, 12), model_requests=50))

        with owned_session(factory, alice) as session:
            yesterday = QuotaLedger(session).allowance(day=date(2026, 12, 12))
            today = QuotaLedger(session).allowance(day=date(2026, 12, 13))

        assert yesterday.is_exhausted
        assert today.spent == 0
