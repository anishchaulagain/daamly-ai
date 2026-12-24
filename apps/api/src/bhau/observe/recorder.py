"""Recording every model call: a row, a span and a log line.

``RecordingProvider`` wraps whichever provider is configured, so the clients
and providers stay unaware of it and every call is recorded the same way.

Recording must never cost a scan. A database that cannot take the row, or a
tracer that throws, is logged and ignored: losing one usage row is a gap in
a chart, and failing a scan over it would be the observability layer
causing the outage it exists to explain.
"""

from __future__ import annotations

import logging
import time

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode, Tracer
from sqlalchemy.orm import Session, sessionmaker

from bhau.core.models import ModelCall, ModelCallOutcome
from bhau.core.scoping import owned_session
from bhau.llm import (
    LLMAuthError,
    LLMError,
    LLMOutputError,
    LLMProvider,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMUnavailableError,
    TokenUsage,
)
from bhau.llm.pricing import PriceBook

from .context import current

logger = logging.getLogger(__name__)

_OUTCOMES: tuple[tuple[type[LLMError], ModelCallOutcome], ...] = (
    (LLMAuthError, ModelCallOutcome.AUTH_ERROR),
    (LLMUnavailableError, ModelCallOutcome.UNAVAILABLE),
    (LLMRequestError, ModelCallOutcome.REQUEST_ERROR),
    (LLMRefusalError, ModelCallOutcome.REFUSAL),
    (LLMOutputError, ModelCallOutcome.OUTPUT_ERROR),
)


def outcome_of(error: LLMError) -> ModelCallOutcome:
    for kind, outcome in _OUTCOMES:
        if isinstance(error, kind):
            return outcome
    return ModelCallOutcome.REQUEST_ERROR


class RecordingProvider:
    """A provider that records each call it passes through."""

    def __init__(
        self,
        inner: LLMProvider,
        sessions: sessionmaker[Session] | None,
        prices: PriceBook | None = None,
        *,
        tracer: Tracer | None = None,
    ) -> None:
        """
        ``sessions`` may be ``None`` to record spans and logs only -- the
        evals, which belong to no user.
        """
        self._inner = inner
        self._sessions = sessions
        self._prices = prices or PriceBook()
        self._tracer = tracer or trace.get_tracer("bhau.llm")

    @property
    def name(self) -> str:
        return self._inner.name

    def complete(self, request: LLMRequest) -> LLMResult:
        # Named and attributed per the OpenTelemetry GenAI conventions, so any
        # backend that understands them shows model calls as model calls.
        with self._tracer.start_as_current_span(f"chat {request.model}") as span:
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.provider.name", self._inner.name)
            span.set_attribute("gen_ai.request.model", request.model)
            span.set_attribute("bhau.stage", request.purpose)

            started = time.perf_counter()
            try:
                result = self._inner.complete(request)
            except LLMError as error:
                latency_ms = round((time.perf_counter() - started) * 1000)
                outcome = outcome_of(error)
                span.set_status(Status(StatusCode.ERROR, str(error)))
                span.set_attribute("error.type", outcome.value)
                self._record(request, request.model, outcome, TokenUsage(), latency_ms, error=error)
                raise

            cost = self._prices.cost(result.model, result.usage)
            span.set_attribute("gen_ai.response.model", result.model)
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
            if result.request_id:
                span.set_attribute("gen_ai.response.id", result.request_id)
            if cost is not None:
                span.set_attribute("bhau.cost_usd", cost)

            self._record(
                request,
                result.model,
                ModelCallOutcome.OK,
                result.usage,
                result.latency_ms,
                cost=cost,
                request_id=result.request_id,
            )
            return result

    def _record(
        self,
        request: LLMRequest,
        model: str,
        outcome: ModelCallOutcome,
        usage: TokenUsage,
        latency_ms: int,
        *,
        cost: float | None = None,
        request_id: str | None = None,
        error: LLMError | None = None,
    ) -> None:
        logger.info(
            "model call %s %s/%s %s in %dms, %d in / %d out tokens, cost %s",
            request.purpose or "-",
            self._inner.name,
            model,
            outcome.value,
            latency_ms,
            usage.input_tokens,
            usage.output_tokens,
            "unknown" if cost is None else f"${cost:.4f}",
        )

        context = current()
        if self._sessions is None or context is None:
            return

        try:
            with owned_session(self._sessions, context.user_id) as session:
                session.add(
                    ModelCall(
                        scan_id=context.scan_id,
                        stage=request.purpose or "unknown",
                        provider=self._inner.name,
                        model=model,
                        outcome=outcome,
                        error=str(error)[:2000] if error is not None else None,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                        cache_read_tokens=usage.cache_read_tokens,
                        cache_write_tokens=usage.cache_write_tokens,
                        cost_usd=cost,
                        latency_ms=latency_ms,
                        request_id=request_id,
                    )
                )
        except Exception:
            logger.warning("could not record a model call", exc_info=True)
