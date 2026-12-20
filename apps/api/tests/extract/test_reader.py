"""Seam: TextReader.identify().

What this catches: whether a quotation that says what it is for produces a
query that says so too. Found by running the pipeline live: a PDF reading
"Item: Dell Vostro 15 3520 Laptop" came out with no brand and no model,
because only the vision model ever supplied either and a text-layer PDF
rightly skips it.

What this misses: whether the model reads the text correctly. That is the
model's job; these tests pin what is sent, what is believed, and what happens
when nothing answers.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from bhau.extract.reader import MAX_TEXT_CHARS, NoReaderModelAvailableError, TextReader
from bhau.vision.client import VisionAuthError, VisionError

QUOTATION = """KATHMANDU COMPUTER CENTRE
New Road, Kathmandu | PAN 601234567
QUOTATION   Bill No. 4471
Item: Dell Vostro 15 3520 Laptop
Processor: Intel Core i5 1235U 12th Gen
Memory: 16GB DDR4   Storage: 512GB SSD
Total: Rs 1,31,500"""

ANSWER = {
    "brand": "Dell",
    "product_type": "laptop",
    "model_guess": "Vostro 15 3520",
    "color": None,
    "visible_logos": [],
    "condition": "new",
    "distinguishing_features": ["Intel Core i5 1235U"],
    "confidence": 0.9,
}


def _completion(payload: dict[str, Any] | str) -> dict[str, Any]:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def _reader(handler: Any, models: list[str] | None = None, key: str = "test-key") -> TextReader:
    return TextReader(
        api_key=key,
        models=["model-a:free", "model-b:free"] if models is None else models,
        http=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://x/api/v1"),
    )


class TestReading:
    def test_a_quotation_yields_a_brand_and_model(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(ANSWER))

        identity = _reader(handler).identify(QUOTATION)

        assert identity.brand == "Dell"
        assert identity.model_guess == "Vostro 15 3520"
        assert identity.model_used == "model-a:free"

    def test_the_text_reaches_the_model(self) -> None:
        sent: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            sent.update(json.loads(request.content))
            return httpx.Response(200, json=_completion(ANSWER))

        _reader(handler).identify(QUOTATION)

        prompt = sent["messages"][0]["content"]
        assert "Dell Vostro 15 3520" in prompt
        assert sent["temperature"] == 0

    def test_long_text_is_trimmed_before_sending(self) -> None:
        """A quotation is a page. A scanned catalogue is not, and sending
        all of it spends context on everything but the product."""
        sent: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            sent.update(json.loads(request.content))
            return httpx.Response(200, json=_completion(ANSWER))

        _reader(handler).identify("x" * (MAX_TEXT_CHARS * 3))

        assert sent["messages"][0]["content"].count("x") <= MAX_TEXT_CHARS + 50

    def test_a_brand_repeated_in_the_model_is_removed(self) -> None:
        """Models put the brand in model_guess about half the time, whatever
        the prompt says. Left in, every name on screen read "Dell Dell"."""
        repeated = dict(ANSWER, model_guess="Dell Vostro 15 3520")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(repeated))

        assert _reader(handler).identify(QUOTATION).model_guess == "Vostro 15 3520"

    def test_a_fenced_answer_is_still_read(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_completion(f"```json\n{json.dumps(ANSWER)}\n```"))

        assert _reader(handler).identify(QUOTATION).brand == "Dell"


class TestFailover:
    def test_a_busy_model_falls_through_to_the_next(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if json.loads(request.content)["model"] == "model-a:free":
                return httpx.Response(429)
            return httpx.Response(200, json=_completion(ANSWER))

        assert _reader(handler).identify(QUOTATION).model_used == "model-b:free"

    def test_a_model_rejecting_the_request_falls_through_too(self) -> None:
        """Seen live: a free model id that had stopped existing returned
        400. One model's quirk should cost one attempt, not the scan."""

        def handler(request: httpx.Request) -> httpx.Response:
            if json.loads(request.content)["model"] == "model-a:free":
                return httpx.Response(400, json={"error": "not a valid model ID"})
            return httpx.Response(200, json=_completion(ANSWER))

        assert _reader(handler).identify(QUOTATION).model_used == "model-b:free"

    def test_prose_instead_of_json_falls_through(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if json.loads(request.content)["model"] == "model-a:free":
                return httpx.Response(200, json=_completion("It looks like a laptop!"))
            return httpx.Response(200, json=_completion(ANSWER))

        assert _reader(handler).identify(QUOTATION).model_used == "model-b:free"

    def test_every_model_failing_raises_an_identification_error(self) -> None:
        """A VisionError, so the pipeline stops the scan exactly as it does
        when a photo cannot be identified."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429)

        with pytest.raises(VisionError):
            _reader(handler).identify(QUOTATION)

    def test_a_rejected_key_fails_immediately(self) -> None:
        attempts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(json.loads(request.content)["model"])
            return httpx.Response(401)

        with pytest.raises(VisionAuthError):
            _reader(handler).identify(QUOTATION)

        assert len(attempts) == 1


class TestRefusingEarly:
    def test_no_key_says_so_without_a_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request should be made without a key")

        with pytest.raises(NoReaderModelAvailableError, match="API key"):
            _reader(handler, key="").identify(QUOTATION)

    def test_empty_text_is_refused_without_a_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no request should be made for empty text")

        with pytest.raises(NoReaderModelAvailableError):
            _reader(handler).identify("   \n  ")
