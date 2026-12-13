"""Seam: ModelRegistry.models().

What this catches: how often we hit OpenRouter for the catalog, and what the
pipeline is given when that call fails. The registry sits between a changing
third-party list and a pipeline that must keep working, so its failure
behavior matters more than its happy path.

What this misses: the selection rules themselves, which test_catalog covers.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from bhau.vision.catalog import DEFAULT_PREFERENCES
from bhau.vision.registry import CATALOG_TTL_SECONDS, ModelRegistry


class FakeClock:
    """A clock the test moves by hand, so TTL behavior needs no sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _registry(handler: Any, clock: FakeClock | None = None) -> tuple[ModelRegistry, FakeClock]:
    clock = clock or FakeClock()
    return (
        ModelRegistry(
            http=httpx.Client(
                transport=httpx.MockTransport(handler),
                base_url="https://openrouter.ai/api/v1",
            ),
            clock=clock,
        ),
        clock,
    )


def test_resolves_models_from_the_live_catalog(catalog: dict[str, Any]) -> None:
    registry, _ = _registry(lambda request: httpx.Response(200, json=catalog))

    models = registry.models()

    assert "nvidia/nemotron-3.5-super-vl:free" in models
    assert not any(m.startswith("anthropic/") for m in models)


def test_catalog_is_fetched_once_and_cached(catalog: dict[str, Any]) -> None:
    """The catalog is large and changes slowly. Re-fetching it per scan would
    add latency to every upload for nothing."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=catalog)

    registry, _ = _registry(handler)

    registry.models()
    registry.models()
    registry.models()

    assert calls == 1


def test_catalog_refreshes_once_stale(catalog: dict[str, Any]) -> None:
    """Free model availability churns, so a long-lived process must notice."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=catalog)

    registry, clock = _registry(handler)

    registry.models()
    clock.advance(CATALOG_TTL_SECONDS + 1)
    registry.models()

    assert calls == 2


def test_a_failed_refresh_keeps_serving_the_last_good_list(
    catalog: dict[str, Any],
) -> None:
    """OpenRouter being briefly unreachable must not take the pipeline down.

    We already know a set of working models; a transient catalog outage is no
    reason to stop using them.
    """
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=catalog)
        return httpx.Response(503, text="service unavailable")

    registry, clock = _registry(handler)
    first = registry.models()

    clock.advance(CATALOG_TTL_SECONDS + 1)
    second = registry.models()

    assert second == first


def test_failure_on_the_very_first_fetch_falls_back_to_known_models() -> None:
    """With no cached list and no catalog, the pipeline still needs something
    to try. A stale guess beats refusing every upload outright."""
    registry, _ = _registry(lambda request: httpx.Response(503, text="down"))

    models = registry.models()

    assert models == list(DEFAULT_PREFERENCES)


def test_a_catalog_with_no_usable_models_falls_back_too() -> None:
    """A well-formed response can still be useless -- every free vision model
    could go paid on the same day."""
    registry, _ = _registry(lambda request: httpx.Response(200, json={"data": []}))

    assert registry.models() == list(DEFAULT_PREFERENCES)


def test_refresh_can_be_forced(catalog: dict[str, Any]) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=catalog)

    registry, _ = _registry(handler)

    registry.models()
    registry.models(force_refresh=True)

    assert calls == 2


def test_default_ttl_is_hours_not_minutes() -> None:
    """Refreshing aggressively would add pointless latency; the catalog moves
    on the order of weeks."""
    assert 3600 <= CATALOG_TTL_SECONDS <= 86_400


def test_catalog_request_is_authenticated() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": []})

    registry = ModelRegistry(
        api_key="test-key",
        http=httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url="https://openrouter.ai/api/v1",
        ),
    )
    registry.models()

    assert captured["auth"] == "Bearer test-key"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failure_on_catalog_still_falls_back(status: int) -> None:
    """A bad key is worth surfacing, but not by taking the registry down --
    the client raises a clear auth error on the next real call anyway."""
    registry, _ = _registry(lambda request: httpx.Response(status, text="nope"))

    assert registry.models() == list(DEFAULT_PREFERENCES)
