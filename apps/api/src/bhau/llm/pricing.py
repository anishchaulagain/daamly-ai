"""What a model request cost, from list prices.

An estimate, and labelled as one: the provider's invoice is the truth. What
it is good for is the shape of spending -- which stage, which model, how it
moves when a prompt or model changes -- and that needs prices that are right
to within a rounding error, not to the cent.

Anthropic's first-party list prices as of 2026-11 are built in. Anything else,
including every OpenAI and gateway model, comes from ``BHAU_MODEL_PRICES``:
an unknown model records no cost rather than a plausible one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .types import TokenUsage


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float | None = None
    """Defaults to a tenth of the input price."""

    cache_write: float | None = None
    """Defaults to 1.25 times the input price (five-minute cache)."""

    def cost(self, usage: TokenUsage) -> float:
        cache_read = self.cache_read if self.cache_read is not None else self.input * 0.1
        cache_write = self.cache_write if self.cache_write is not None else self.input * 1.25
        total = (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_tokens * cache_read
            + usage.cache_write_tokens * cache_write
        )
        return total / 1_000_000


KNOWN_PRICES: Mapping[str, Price] = {
    "claude-fable-5-2": Price(8.00, 40.00, cache_read=0.20),
    "claude-fable-5-1": Price(10.00, 50.00),
    "claude-fable-5": Price(10.00, 50.00),
    "claude-opus-5-5": Price(4.00, 20.00, cache_read=0.20),
    "claude-opus-5": Price(5.00, 25.00),
    "claude-opus-4-8": Price(5.00, 25.00),
    "claude-opus-4-7": Price(5.00, 25.00),
    "claude-opus-4-6": Price(5.00, 25.00),
    "claude-sonnet-5-5": Price(2.00, 10.00, cache_read=0.10),
    "claude-sonnet-5": Price(2.00, 10.00),
    "claude-sonnet-4-6": Price(3.00, 15.00),
    "claude-haiku-5-5": Price(0.10, 0.50),
    "claude-haiku-4-5": Price(1.00, 5.00),
}


class PriceBook:
    """Looks up a model's price, preferring the deployment's own figures."""

    def __init__(self, overrides: Mapping[str, tuple[float, float]] | None = None) -> None:
        """``overrides`` maps a model name to (input, output) dollars per
        million tokens, as ``BHAU_MODEL_PRICES`` gives them."""
        self._prices: dict[str, Price] = dict(KNOWN_PRICES)
        for model, (input_price, output_price) in (overrides or {}).items():
            self._prices[model] = Price(input_price, output_price)

    def price(self, model: str) -> Price | None:
        """The price for ``model``.

        A gateway names models with a vendor prefix ("anthropic/claude-...").
        The bare name is tried after the full one, so a gateway routing to a
        known model is priced without an override.
        """
        if model in self._prices:
            return self._prices[model]
        return self._prices.get(model.rsplit("/", 1)[-1])

    def cost(self, model: str, usage: TokenUsage) -> float | None:
        price = self.price(model)
        return None if price is None else round(price.cost(usage), 6)
