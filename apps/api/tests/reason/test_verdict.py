"""Seam: VerdictClient.explain().

What this catches: what reaches the model, what is believed from what comes
back, and what happens when nothing comes back at all.

The table is already computed and already correct. The only ways this stage
can damage it are by feeding the model something it should not reason about,
by repeating a claim the model made up, or by failing the whole scan when a
free model is rate-limited. All three are tested here.

What this misses: whether the advice is any good. No test can assert that a
recommendation is wise -- only that it refers to listings that exist and
numbers that were given.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from bhau.match.match import Match, MatchOutcome, MatchVerdict
from bhau.reason.stats import PriceTable, build_price_table
from bhau.reason.verdict import (
    NoVerdictModelAvailableError,
    VerdictAuthError,
    VerdictClient,
    build_prompt,
    row_id,
)
from bhau.search.listing import Condition, Listing


def ids() -> list[str]:
    """The ids the table actually mints.

    Computed rather than written down: the id scheme is a contract between
    the prompt and the grounding check, and a test that hardcodes one is
    asserting a spelling instead of the contract.
    """
    table_ = table()
    return [row_id(row) for row in table_.rows]


def verdict_json(cites: list[str] | None = None) -> dict[str, Any]:
    return {
        "recommendation": "Buy from NeoStore -- cheapest with an official warranty.",
        "cites": ids() if cites is None else cites,
        "spread_explanation": "The cheaper listing is a grey import with no bill.",
        "caveats": ["Confirm the warranty is Nepali, not international."],
    }


def _completion(payload: dict[str, Any] | str) -> dict[str, Any]:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return {"id": "gen-test", "choices": [{"message": {"role": "assistant", "content": content}}]}


def _client(handler: Any, models: list[str] | None = None) -> VerdictClient:
    transport = httpx.MockTransport(handler)
    # `models is None` rather than a falsy check: an explicitly empty list is
    # a case under test, not a request for the default.
    return VerdictClient(
        api_key="test-key",
        models=["model-a:free", "model-b:free"] if models is None else models,
        http=httpx.Client(transport=transport, base_url="https://openrouter.ai/api/v1"),
    )


def match(price: int, slug: str, title: str, **overrides: object) -> Match:
    base: dict[str, object] = {
        "url": f"https://neostore.com.np/p/{slug}",
        "title": title,
        "store": "neostore.com.np",
        "price_npr": price,
    }
    base.update(overrides)
    return Match(
        listing=Listing(**base),  # type: ignore[arg-type]
        verdict=MatchVerdict.LIKELY,
        confidence=0.9,
        reasons=["Model present in the title"],
    )


def table() -> PriceTable:
    return build_price_table(
        MatchOutcome(
            comparable=[
                match(171_500, "cheap", "iPhone 15 Pro 256GB - HK Version, No Warranty"),
                match(189_000, "dear", "iPhone 15 Pro 256GB - Official Warranty, VAT bill"),
            ]
        )
    )


class TestWhatReachesTheModel:
    def test_the_prompt_carries_the_computed_totals(self) -> None:
        prompt = build_prompt("iPhone 15 Pro 256GB", table())

        assert "171500" in prompt.replace(",", "")
        assert "189000" in prompt.replace(",", "")

    def test_the_prompt_carries_the_drivers_behind_each_price(self) -> None:
        """The model is told *why* a listing is cheap rather than left to
        infer it. Asked to guess, it will produce a fluent answer whether or
        not it has grounds for one."""
        prompt = build_prompt("iPhone 15 Pro 256GB", table())

        assert "Grey import" in prompt
        assert "Official warranty" in prompt

    def test_no_urls_reach_the_model(self) -> None:
        """A URL invites reasoning about the domain in it. The point is that
        the model reasons only about what the table says."""
        prompt = build_prompt("iPhone 15 Pro 256GB", table())

        assert "https://" not in prompt

    def test_a_thin_sample_is_labelled_as_one(self) -> None:
        """Two listings produce a median with a false air of authority, and a
        model handed one will describe it as the market rate."""
        prompt = build_prompt("iPhone 15 Pro 256GB", table())

        assert "median" not in prompt.lower() or "Too few listings" in prompt

    def test_unstated_delivery_is_declared(self) -> None:
        prompt = build_prompt("iPhone 15 Pro 256GB", table())

        assert "not stated" in prompt


class TestGrounding:
    def test_a_verdict_citing_real_listings_is_grounded(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(verdict_json()))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert verdict.is_grounded
        assert set(verdict.cites) == set(ids())
        assert verdict.model_used == "model-a:free"

    def test_an_invented_listing_is_stripped_and_recorded(self) -> None:
        """A model naming a listing that does not exist has stopped
        describing the comparison and started composing one."""
        invented = verdict_json(cites=[ids()[0], "daraz-999"])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(invented))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert verdict.cites == [ids()[0]]
        assert verdict.dropped_citations == ["daraz-999"]

    def test_a_verdict_with_an_invented_citation_is_not_grounded(self) -> None:
        """So the caller can show the table on its own rather than prose that
        referred to something imaginary."""
        invented = verdict_json(cites=["daraz-999"])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(invented))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert not verdict.is_grounded

    def test_a_recommendation_citing_nothing_is_not_grounded(self) -> None:
        """Advice about no particular listing is indistinguishable from a
        model talking around the question."""
        vague = verdict_json(cites=[])

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(vague))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert not verdict.is_grounded


class TestFailover:
    def test_a_rate_limited_model_falls_through_to_the_next(self) -> None:
        """429 is an ordinary Tuesday on the free tier. It says nothing about
        the question, so another model may well answer it."""
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            model = json.loads(request.content)["model"]
            seen.append(model)
            if model == "model-a:free":
                return httpx.Response(429, json={"error": "rate limited"})
            return httpx.Response(200, json=_completion(verdict_json()))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert seen == ["model-a:free", "model-b:free"]
        assert verdict.model_used == "model-b:free"

    def test_prose_instead_of_json_falls_through(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            model = json.loads(request.content)["model"]
            if model == "model-a:free":
                return httpx.Response(200, json=_completion("Well, it depends on your budget!"))
            return httpx.Response(200, json=_completion(verdict_json()))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert verdict.model_used == "model-b:free"

    def test_json_in_a_markdown_fence_is_still_read(self) -> None:
        """Models fence their JSON whatever the prompt asks. Stripping the
        fence is cheaper than spending another of 50 daily requests."""
        fenced = f"```json\n{json.dumps(verdict_json())}\n```"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(fenced))

        verdict = _client(handler).explain("iPhone 15 Pro", table())

        assert verdict.is_grounded

    def test_every_model_failing_raises_rather_than_inventing(self) -> None:
        """The caller shows the table without an explanation. Silence is a
        safe degradation; a guessed verdict is not."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": "rate limited"})

        with pytest.raises(NoVerdictModelAvailableError):
            _client(handler).explain("iPhone 15 Pro", table())

    def test_a_rejected_key_fails_immediately(self) -> None:
        """Every model shares the one credential, so trying them all reports
        'everything failed' when the fault is a single wrong variable."""
        attempts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(json.loads(request.content)["model"])
            return httpx.Response(401, json={"error": "invalid key"})

        with pytest.raises(VerdictAuthError):
            _client(handler).explain("iPhone 15 Pro", table())

        assert len(attempts) == 1


class TestSpendingRequests:
    def test_a_table_with_no_prices_does_not_call_a_model(self) -> None:
        """Spending one of 50 daily requests to be told there is no best
        price is the kind of waste the whole caching strategy exists to
        avoid."""
        called = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json=_completion(verdict_json()))

        verdict = _client(handler).explain("iPhone 15 Pro", build_price_table(MatchOutcome()))

        assert not called
        assert not verdict.is_grounded

    def test_no_configured_models_is_an_error_not_a_silent_pass(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(verdict_json()))

        with pytest.raises(NoVerdictModelAvailableError):
            _client(handler, models=[]).explain("iPhone 15 Pro", table())


class TestRequestShape:
    def test_the_table_is_sent_as_the_user_message_under_a_system_rule(self) -> None:
        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content))
            return httpx.Response(200, json=_completion(verdict_json()))

        _client(handler).explain("iPhone 15 Pro", table())

        system, user = captured["messages"]
        assert system["role"] == "system"
        assert "Never state a price" in system["content"]
        assert user["role"] == "user"
        assert "iPhone 15 Pro" in user["content"]

    def test_used_listings_are_sent_labelled_as_used(self) -> None:
        """So the model cannot recommend a used unit as the cheapest new one.
        The separation is computed; the model has to be told about it."""
        priced = build_price_table(
            MatchOutcome(
                comparable=[
                    match(189_000, "new", "iPhone 15 Pro 256GB"),
                    match(
                        142_000,
                        "used",
                        "iPhone 15 Pro 256GB",
                        condition=Condition.USED,
                    ),
                ]
            )
        )

        prompt = build_prompt("iPhone 15 Pro", priced)

        assert "used" in prompt
        assert "not comparable" in prompt
