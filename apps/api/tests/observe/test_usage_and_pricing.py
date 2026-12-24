"""Seams: PriceBook.cost(), summarise(), and the log context.

What this catches: costs from list prices and overrides, an unknown model
staying unpriced instead of guessed, the per-stage grouping and percentiles
the usage page shows, and log lines tagged with their scan.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from bhau.core.models import ModelCall, ModelCallOutcome
from bhau.core.scoping import owned_session
from bhau.llm import TokenUsage
from bhau.llm.pricing import PriceBook
from bhau.observe.context import scan_context
from bhau.observe.logs import JsonFormatter, ScanContextFilter
from bhau.observe.usage import percentile, summarise
from sqlalchemy.orm import Session, sessionmaker

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class TestPricing:
    def test_a_known_model_is_priced_from_the_list(self) -> None:
        cost = PriceBook().cost(
            "claude-haiku-5-5", TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
        )

        assert cost == pytest.approx(0.60)

    def test_cache_reads_use_their_own_rate(self) -> None:
        cost = PriceBook().cost("claude-opus-5-5", TokenUsage(cache_read_tokens=1_000_000))

        assert cost == pytest.approx(0.20)

    def test_a_gateway_prefix_still_finds_the_price(self) -> None:
        assert PriceBook().price("anthropic/claude-opus-5-5") is not None

    def test_an_override_prices_a_model_the_list_does_not_know(self) -> None:
        book = PriceBook({"gpt-test": (1.0, 4.0)})

        cost = book.cost("gpt-test", TokenUsage(input_tokens=500_000, output_tokens=250_000))

        assert cost == pytest.approx(1.5)

    def test_an_unknown_model_is_unpriced_not_guessed(self) -> None:
        assert PriceBook().cost("mystery-model", TokenUsage(input_tokens=10)) is None


def _call(
    stage: str,
    *,
    model: str = "claude-opus-5-5",
    outcome: ModelCallOutcome = ModelCallOutcome.OK,
    latency_ms: int = 1_000,
    cost: float | None = 0.01,
    ago: timedelta = timedelta(hours=1),
    error: str | None = None,
) -> ModelCall:
    return ModelCall(
        stage=stage,
        provider="anthropic",
        model=model,
        outcome=outcome,
        error=error,
        input_tokens=1_000,
        output_tokens=100,
        cost_usd=cost,
        latency_ms=latency_ms,
        created_at=NOW - ago,
    )


class TestSummary:
    def test_calls_are_grouped_by_stage_and_model(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            session.add_all(
                [
                    _call("vision", latency_ms=1_000),
                    _call("vision", latency_ms=3_000),
                    _call("verdict", model="claude-haiku-5-5", latency_ms=500),
                ]
            )

        with owned_session(factory, alice) as session:
            report = summarise(session, days=30, now=NOW)

        assert report.totals.calls == 3
        assert report.totals.input_tokens == 3_000
        assert report.totals.cost_usd == pytest.approx(0.03)
        vision, verdict = report.groups
        assert (vision.stage, vision.calls, vision.p50_ms, vision.p95_ms) == (
            "vision",
            2,
            1_000,
            3_000,
        )
        assert (verdict.model, verdict.calls) == ("claude-haiku-5-5", 1)

    def test_failures_are_counted_and_listed_newest_first(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            session.add_all(
                [
                    _call("vision"),
                    _call(
                        "vision",
                        outcome=ModelCallOutcome.UNAVAILABLE,
                        cost=None,
                        ago=timedelta(hours=3),
                        error="older",
                    ),
                    _call(
                        "verdict",
                        outcome=ModelCallOutcome.REFUSAL,
                        cost=None,
                        ago=timedelta(hours=2),
                        error="newer",
                    ),
                ]
            )

        with owned_session(factory, alice) as session:
            report = summarise(session, days=30, now=NOW)

        assert report.totals.failures == 2
        assert [call.error for call in report.recent_failures] == ["newer", "older"]
        # A failure's latency is how long it took to give up: left out.
        (vision,) = [group for group in report.groups if group.stage == "vision"]
        assert vision.failures == 1
        assert vision.p95_ms == 1_000

    def test_unpriced_successes_are_counted_so_the_total_is_not_mistaken_for_complete(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            session.add_all([_call("vision"), _call("vision", model="mystery", cost=None)])

        with owned_session(factory, alice) as session:
            report = summarise(session, days=30, now=NOW)

        assert report.totals.unpriced_calls == 1
        (unpriced,) = [group for group in report.groups if group.model == "mystery"]
        assert unpriced.cost_usd is None

    def test_only_the_requested_period_is_counted(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        with owned_session(factory, alice) as session:
            session.add_all([_call("vision"), _call("vision", ago=timedelta(days=10))])

        with owned_session(factory, alice) as session:
            assert summarise(session, days=7, now=NOW).totals.calls == 1

    def test_another_users_calls_are_not_counted(
        self, factory: sessionmaker[Session], alice: uuid.UUID, bob: uuid.UUID
    ) -> None:
        with owned_session(factory, bob) as session:
            session.add(_call("vision"))

        with owned_session(factory, alice) as session:
            assert summarise(session, days=30, now=NOW).totals.calls == 0


@pytest.mark.parametrize(
    ("values", "fraction", "expected"),
    [([], 0.5, 0), ([7], 0.95, 7), ([1, 2, 3, 4], 0.5, 2), (list(range(1, 101)), 0.95, 95)],
)
def test_percentile_is_nearest_rank(values: list[int], fraction: float, expected: int) -> None:
    assert percentile(values, fraction) == expected


class TestLogContext:
    def _record(self) -> logging.LogRecord:
        record = logging.LogRecord("bhau.test", logging.INFO, __file__, 1, "hello", None, None)
        ScanContextFilter().filter(record)
        return record

    def test_a_line_inside_a_scan_carries_its_id(self) -> None:
        scan_id = uuid.uuid4()

        with scan_context(uuid.uuid4(), scan_id):
            record = self._record()

        assert record.__dict__["scan_id"] == str(scan_id)

    def test_a_line_outside_a_scan_says_so(self) -> None:
        assert self._record().__dict__["scan_id"] == "-"

    def test_json_lines_are_one_object_each(self) -> None:
        scan_id = uuid.uuid4()
        with scan_context(uuid.uuid4(), scan_id):
            record = self._record()

        entry = json.loads(JsonFormatter().format(record))

        assert entry["message"] == "hello"
        assert entry["level"] == "info"
        assert entry["scan_id"] == str(scan_id)
