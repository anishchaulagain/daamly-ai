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

import pytest
from bhau.extract.reader import MAX_TEXT_CHARS, TextReader
from bhau.llm import LLMAuthError, LLMUnavailableError, TextPart
from bhau.vision.client import IdentificationError, IdentityAnswer, VisionAuthError, VisionError

from ..fakes import FakeProvider, prompt_text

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


def _reader(provider: FakeProvider, model: str = "text-model") -> TextReader:
    return TextReader(provider, model)


class TestReading:
    def test_a_quotation_yields_a_brand_and_model(self) -> None:
        identity = _reader(FakeProvider(ANSWER, model="text-model")).identify(QUOTATION)

        assert identity.brand == "Dell"
        assert identity.model_guess == "Vostro 15 3520"
        assert identity.model_used == "text-model"

    def test_the_text_reaches_the_model(self) -> None:
        provider = FakeProvider(ANSWER)

        _reader(provider, model="claude-opus-5-5").identify(QUOTATION)

        assert "Dell Vostro 15 3520" in prompt_text(provider.last)
        assert all(isinstance(part, TextPart) for part in provider.last.prompt)
        assert provider.last.model == "claude-opus-5-5"
        assert provider.last.schema is IdentityAnswer
        assert provider.last.purpose == "reader"

    def test_long_text_is_trimmed_before_sending(self) -> None:
        """A quotation is a page. A scanned catalogue is not, and sending
        all of it pays for context spent on everything but the product."""
        provider = FakeProvider(ANSWER)

        _reader(provider).identify("x" * (MAX_TEXT_CHARS * 3))

        assert prompt_text(provider.last).count("x") <= MAX_TEXT_CHARS + 50

    def test_a_brand_repeated_in_the_model_is_removed(self) -> None:
        """Models put the brand in model_guess about half the time, whatever
        the prompt says. Left in, every name on screen read "Dell Dell"."""
        repeated = dict(ANSWER, model_guess="Dell Vostro 15 3520")

        assert _reader(FakeProvider(repeated)).identify(QUOTATION).model_guess == "Vostro 15 3520"

    def test_a_fenced_answer_is_still_read(self) -> None:
        fenced = f"```json\n{json.dumps(ANSWER)}\n```"

        assert _reader(FakeProvider(fenced)).identify(QUOTATION).brand == "Dell"


class TestFailures:
    def test_a_provider_failure_is_an_identification_error(self) -> None:
        """A VisionError, so the pipeline stops the scan exactly as it does
        when a photo cannot be identified."""
        provider = FakeProvider(LLMUnavailableError("Anthropic is rate limiting requests"))

        with pytest.raises(VisionError, match="rate limiting"):
            _reader(provider).identify(QUOTATION)

    def test_a_rejected_key_is_reported_as_a_key_problem(self) -> None:
        with pytest.raises(VisionAuthError):
            _reader(FakeProvider(LLMAuthError("rejected the API key"))).identify(QUOTATION)

    def test_prose_instead_of_json_is_an_identification_error(self) -> None:
        with pytest.raises(IdentificationError):
            _reader(FakeProvider("It looks like a laptop!")).identify(QUOTATION)


class TestRefusingEarly:
    def test_no_provider_says_which_setting_is_missing(self) -> None:
        reader = TextReader(None, unavailable="Set BHAU_LLM_PROVIDER")

        with pytest.raises(IdentificationError, match="BHAU_LLM_PROVIDER"):
            reader.identify(QUOTATION)

    def test_empty_text_is_refused_without_a_request(self) -> None:
        provider = FakeProvider()

        with pytest.raises(IdentificationError):
            _reader(provider).identify("   \n  ")

        assert provider.requests == []
