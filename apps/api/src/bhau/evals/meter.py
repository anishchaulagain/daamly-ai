"""Counting what an eval run spends.

Eval calls belong to no user, so they are not written to ``model_calls``;
the recorder still traces and logs them. What they cost goes into the run's
results file instead, next to the score it bought.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from bhau.core.models import ModelCallOutcome
from bhau.llm import LLMError, LLMProvider, LLMRequest, LLMResult, TokenUsage
from bhau.llm.pricing import PriceBook
from bhau.observe.recorder import outcome_of


@dataclass(frozen=True, slots=True)
class Call:
    purpose: str
    model: str
    outcome: ModelCallOutcome
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    latency_ms: int


class MeteredProvider:
    """A provider that keeps a list of every call it passed through."""

    def __init__(self, inner: LLMProvider, prices: PriceBook) -> None:
        self._inner = inner
        self._prices = prices
        self.calls: list[Call] = []

    @property
    def name(self) -> str:
        return self._inner.name

    def complete(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        try:
            result = self._inner.complete(request)
        except LLMError as error:
            self.calls.append(
                Call(
                    purpose=request.purpose,
                    model=request.model,
                    outcome=outcome_of(error),
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=None,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                )
            )
            raise

        usage: TokenUsage = result.usage
        self.calls.append(
            Call(
                purpose=request.purpose,
                model=result.model,
                outcome=ModelCallOutcome.OK,
                input_tokens=usage.input_tokens
                + usage.cache_read_tokens
                + usage.cache_write_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=self._prices.cost(result.model, usage),
                latency_ms=result.latency_ms or round((time.perf_counter() - started) * 1000),
            )
        )
        return result

    def since(self, mark: int) -> list[Call]:
        """The calls made after ``mark``, a previous ``len(calls)``."""
        return self.calls[mark:]
