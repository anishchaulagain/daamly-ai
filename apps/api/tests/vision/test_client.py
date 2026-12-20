"""Seam: VisionClient.identify().

What this catches: the request we actually put on the wire, how a response is
turned into a product identity, and -- most importantly -- what happens when a
model refuses. On a free tier that allows 50 requests a day, failing over to
the next model rather than surfacing an error is the difference between a
working product and one that breaks every afternoon.

What this misses: whether the model's answer is *correct*. No test can assert
that a model correctly recognised a phone.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from bhau.vision.client import (
    NoVisionModelAvailableError,
    VisionAuthError,
    VisionClient,
)

IMAGE = b"\xff\xd8\xff-pretend-this-is-a-jpeg"

IDENTITY_JSON = {
    "brand": "Dell",
    "product_type": "laptop",
    "model_guess": "Vostro 15 3520",
    "color": "black",
    "visible_logos": ["Dell", "Intel"],
    "condition": "new",
    "distinguishing_features": ["15 inch display", "numeric keypad"],
    "confidence": 0.82,
}


def _completion(payload: dict[str, Any]) -> dict[str, Any]:
    """An OpenRouter chat completion wrapping a JSON answer."""
    return {
        "id": "gen-test",
        "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
    }


def _client(handler: Any, models: list[str] | None = None) -> VisionClient:
    transport = httpx.MockTransport(handler)
    # `models is None` rather than a falsy check: an explicitly empty list is a
    # case under test, not a request for the default.
    return VisionClient(
        api_key="test-key",
        models=["model-a:free", "model-b:free"] if models is None else models,
        http=httpx.Client(transport=transport, base_url="https://openrouter.ai/api/v1"),
    )


def test_identifies_a_product_from_an_image() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    identity = _client(handler).identify(IMAGE)

    assert identity.brand == "Dell"
    assert identity.model_guess == "Vostro 15 3520"
    assert identity.confidence == pytest.approx(0.82)


def test_image_is_sent_as_a_base64_data_url() -> None:
    """OpenRouter takes images inline rather than by URL, so the encoding has
    to be exactly right or the model silently sees nothing."""
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    _client(handler).identify(IMAGE, mime_type="image/jpeg")

    parts = captured["messages"][-1]["content"]
    image_part = next(p for p in parts if p["type"] == "image_url")
    expected = base64.b64encode(IMAGE).decode()

    assert image_part["image_url"]["url"] == f"data:image/jpeg;base64,{expected}"


def test_request_is_authenticated() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    _client(handler).identify(IMAGE)

    assert captured["auth"] == "Bearer test-key"


def test_rate_limited_model_falls_over_to_the_next() -> None:
    """429 is the single most likely response on a free tier. Treating it as a
    failure rather than a signal to try the next model would make the product
    unusable."""
    attempted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        attempted.append(model)
        if model == "model-a:free":
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    identity = _client(handler).identify(IMAGE)

    assert attempted == ["model-a:free", "model-b:free"]
    assert identity.brand == "Dell"


def test_model_that_no_longer_exists_falls_over() -> None:
    """A model can vanish between catalog refreshes."""

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        if model == "model-a:free":
            return httpx.Response(404, json={"error": {"message": "no such model"}})
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    assert _client(handler).identify(IMAGE).brand == "Dell"


def test_upstream_error_falls_over() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        if model == "model-a:free":
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    assert _client(handler).identify(IMAGE).brand == "Dell"


def test_unparseable_answer_falls_over() -> None:
    """A model that returns prose instead of JSON is not usable for this, but
    the next one might be."""

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        if model == "model-a:free":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Sure! It looks like a laptop."}}]},
            )
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    assert _client(handler).identify(IMAGE).brand == "Dell"


def test_json_wrapped_in_markdown_fences_is_still_read() -> None:
    """Models wrap JSON in code fences constantly, whatever the prompt says."""
    fenced = "```json\n" + json.dumps(IDENTITY_JSON) + "\n```"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": fenced}}]})

    assert _client(handler).identify(IMAGE).brand == "Dell"


def test_exhausting_every_model_raises_clearly() -> None:
    """When nothing is left, say so loudly. Silently returning an empty
    identity would send the search stage off hunting for nothing."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "rate limited"}})

    with pytest.raises(NoVisionModelAvailableError) as excinfo:
        _client(handler).identify(IMAGE)

    assert "model-a:free" in str(excinfo.value)
    assert "model-b:free" in str(excinfo.value)


def test_no_configured_models_raises_rather_than_calling_out() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("should never reach the network")

    with pytest.raises(NoVisionModelAvailableError):
        _client(handler, models=[]).identify(IMAGE)


def test_bad_api_key_fails_fast_instead_of_blaming_the_models() -> None:
    """An auth failure is not a model problem.

    Falling over through every model on a 401 wastes attempts and produces
    'every vision model failed', which sends you debugging model availability
    when the actual fault is one wrong environment variable.
    """
    attempted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempted.append(json.loads(request.content)["model"])
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    with pytest.raises(VisionAuthError):
        _client(handler).identify(IMAGE)

    assert attempted == ["model-a:free"], "should not have tried the second model"


def test_a_model_rejecting_the_request_falls_through_to_the_next() -> None:
    """This used to stop the scan, on the theory that a 400 meant we built the
    request wrong and every model would reject it identically.

    Live traffic disproved that twice: a free model id that had stopped
    existing, and a music model that refused because it insists on producing
    audio. Each was one model's problem, and the next model answered.
    """
    attempted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        attempted.append(model)
        if model == "model-a:free":
            return httpx.Response(
                400,
                json={"error": {"message": 'requires "modalities" to include "audio"'}},
            )
        return httpx.Response(200, json=_completion(IDENTITY_JSON))

    identity = _client(handler).identify(IMAGE)

    assert attempted == ["model-a:free", "model-b:free"]
    assert identity.model_used == "model-b:free"


def test_a_request_every_model_rejects_still_ends_the_scan() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    with pytest.raises(NoVisionModelAvailableError, match="HTTP 400"):
        _client(handler).identify(IMAGE)


def test_a_missing_api_key_says_so() -> None:
    """Without this the request goes out with a bare "Bearer " and httpx
    rejects it, so a missing environment variable reaches the user as an
    illegal header value rather than as a missing environment variable."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be made without a key")

    client = VisionClient(
        api_key="",
        models=["model-a:free"],
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(NoVisionModelAvailableError, match="API key"):
        client.identify(IMAGE)
