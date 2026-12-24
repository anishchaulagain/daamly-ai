"""Seam: RecordingProvider.complete().

What this catches: that every model call leaves a ``model_calls`` row with
its tokens, cost and outcome, attributed to the right user and scan; that a
failed call is recorded and still raised; that a span carries the GenAI
attributes; and that recording failing never fails the call.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from bhau.core.models import ModelCall, ModelCallOutcome
from bhau.core.scoping import owned_session, unscoped_session
from bhau.llm import (
    LLMAuthError,
    LLMOutputError,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMUnavailableError,
    TextPart,
    TokenUsage,
)
from bhau.llm.pricing import PriceBook
from bhau.observe.context import scan_context
from bhau.observe.recorder import RecordingProvider, outcome_of
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


class StubProvider:
    name = "anthropic"

    def __init__(self, answer: LLMResult | Exception) -> None:
        self.answer = answer

    def complete(self, request: LLMRequest) -> LLMResult:
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


RESULT = LLMResult(
    text="{}",
    model="claude-opus-5-5",
    provider="anthropic",
    usage=TokenUsage(input_tokens=1_000, output_tokens=200),
    latency_ms=1_500,
    request_id="req_1",
)

REQUEST = LLMRequest(model="claude-opus-5-5", prompt=[TextPart("hi")], purpose="vision")


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


def _recorder(
    answer: LLMResult | Exception,
    sessions: sessionmaker[Session] | None,
    spans: InMemorySpanExporter,
) -> RecordingProvider:
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(spans))
    return RecordingProvider(
        StubProvider(answer), sessions, PriceBook(), tracer=tracing.get_tracer("test")
    )


def _calls(factory: sessionmaker[Session]) -> list[ModelCall]:
    with unscoped_session(factory) as session:
        rows = session.execute(select(ModelCall)).scalars().all()
        session.expunge_all()
        return list(rows)


class TestASuccessfulCall:
    def test_is_recorded_with_tokens_cost_and_scan(
        self, factory: sessionmaker[Session], alice: uuid.UUID, spans: InMemorySpanExporter
    ) -> None:
        scan_id = uuid.uuid4()

        with scan_context(alice, scan_id):
            result = _recorder(RESULT, factory, spans).complete(REQUEST)

        assert result is RESULT
        (call,) = _calls(factory)
        assert call.user_id == alice
        assert call.scan_id == scan_id
        assert call.stage == "vision"
        assert call.provider == "anthropic"
        assert call.model == "claude-opus-5-5"
        assert call.outcome is ModelCallOutcome.OK
        assert call.input_tokens == 1_000
        assert call.output_tokens == 200
        assert call.latency_ms == 1_500
        assert call.request_id == "req_1"
        # 1,000 x $4/M + 200 x $20/M
        assert call.cost_usd == pytest.approx(0.008)

    def test_carries_the_genai_span_attributes(
        self, factory: sessionmaker[Session], alice: uuid.UUID, spans: InMemorySpanExporter
    ) -> None:
        with scan_context(alice):
            _recorder(RESULT, factory, spans).complete(REQUEST)

        (span,) = spans.get_finished_spans()
        attributes: dict[str, Any] = dict(span.attributes or {})
        assert span.name == "chat claude-opus-5-5"
        assert attributes["gen_ai.operation.name"] == "chat"
        assert attributes["gen_ai.provider.name"] == "anthropic"
        assert attributes["gen_ai.request.model"] == "claude-opus-5-5"
        assert attributes["gen_ai.usage.input_tokens"] == 1_000
        assert attributes["gen_ai.usage.output_tokens"] == 200
        assert attributes["gen_ai.response.id"] == "req_1"
        assert attributes["bhau.stage"] == "vision"

    def test_an_unpriced_model_records_no_cost(
        self, factory: sessionmaker[Session], alice: uuid.UUID, spans: InMemorySpanExporter
    ) -> None:
        unpriced = LLMResult(text="{}", model="some/new-model", provider="gateway")

        with scan_context(alice):
            _recorder(unpriced, factory, spans).complete(REQUEST)

        (call,) = _calls(factory)
        assert call.cost_usd is None


class TestAFailedCall:
    def test_is_recorded_and_still_raised(
        self, factory: sessionmaker[Session], alice: uuid.UUID, spans: InMemorySpanExporter
    ) -> None:
        failure = LLMUnavailableError("Anthropic is rate limiting requests")

        with scan_context(alice), pytest.raises(LLMUnavailableError):
            _recorder(failure, factory, spans).complete(REQUEST)

        (call,) = _calls(factory)
        assert call.outcome is ModelCallOutcome.UNAVAILABLE
        assert call.error == "Anthropic is rate limiting requests"
        assert call.model == "claude-opus-5-5"
        assert call.cost_usd is None
        (span,) = spans.get_finished_spans()
        assert span.status.status_code is StatusCode.ERROR

    @pytest.mark.parametrize(
        ("error", "outcome"),
        [
            (LLMAuthError("x"), ModelCallOutcome.AUTH_ERROR),
            (LLMUnavailableError("x"), ModelCallOutcome.UNAVAILABLE),
            (LLMRequestError("x"), ModelCallOutcome.REQUEST_ERROR),
            (LLMRefusalError("x"), ModelCallOutcome.REFUSAL),
            (LLMOutputError("x"), ModelCallOutcome.OUTPUT_ERROR),
        ],
    )
    def test_each_error_maps_to_its_outcome(
        self, error: Exception, outcome: ModelCallOutcome
    ) -> None:
        assert outcome_of(error) is outcome  # type: ignore[arg-type]


class TestWhenNotToRecord:
    def test_a_call_outside_a_scan_writes_no_row(
        self, factory: sessionmaker[Session], spans: InMemorySpanExporter
    ) -> None:
        """No user to attribute it to. The span and log line still happen."""
        _recorder(RESULT, factory, spans).complete(REQUEST)

        assert _calls(factory) == []
        assert len(spans.get_finished_spans()) == 1

    def test_without_sessions_nothing_is_written(
        self, alice: uuid.UUID, spans: InMemorySpanExporter
    ) -> None:
        with scan_context(alice):
            assert _recorder(RESULT, None, spans).complete(REQUEST) is RESULT

    def test_a_database_failure_never_fails_the_call(
        self, factory: sessionmaker[Session], spans: InMemorySpanExporter
    ) -> None:
        """Losing a usage row is a gap in a chart; failing the scan over it
        would be the observability layer causing an outage."""
        nobody = uuid.uuid4()  # no such user: the foreign key refuses the row

        with scan_context(nobody):
            result = _recorder(RESULT, factory, spans).complete(REQUEST)

        assert result is RESULT

    def test_rows_belong_to_the_user_in_context(
        self,
        factory: sessionmaker[Session],
        alice: uuid.UUID,
        bob: uuid.UUID,
        spans: InMemorySpanExporter,
    ) -> None:
        with scan_context(bob):
            _recorder(RESULT, factory, spans).complete(REQUEST)

        with owned_session(factory, alice) as session:
            assert session.execute(select(ModelCall)).scalars().all() == []
