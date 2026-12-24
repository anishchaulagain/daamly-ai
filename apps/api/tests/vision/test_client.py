"""Seam: VisionClient.identify().

What this catches: the question put to the provider, how its answer becomes a
product identity, and how each kind of provider failure reaches the pipeline.
The pipeline treats any ``VisionError`` as "nothing to search for", so every
failure has to arrive as one, worded for the person reading it.

What this misses: whether the model's answer is *correct*. That is what the
evals are for; no unit test can assert a model recognised a laptop.
"""

from __future__ import annotations

import json
import re

import pytest
from bhau.llm import (
    ImagePart,
    LLMAuthError,
    LLMOutputError,
    LLMRefusalError,
    LLMRequestError,
    LLMUnavailableError,
    TextPart,
)
from bhau.vision.client import (
    IdentificationError,
    IdentityAnswer,
    VisionAuthError,
    VisionClient,
    VisionError,
)

from ..fakes import FakeProvider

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


def _client(provider: FakeProvider, model: str = "vision-model") -> VisionClient:
    return VisionClient(provider, model)


class TestIdentifying:
    def test_identifies_a_product_from_an_image(self) -> None:
        identity = _client(FakeProvider(IDENTITY_JSON)).identify(IMAGE)

        assert identity.brand == "Dell"
        assert identity.model_guess == "Vostro 15 3520"
        assert identity.confidence == pytest.approx(0.82)

    def test_records_the_model_that_answered(self) -> None:
        """The provider's name for it, which can differ from the one asked
        for -- a gateway alias, or a refusal fallback."""
        identity = _client(FakeProvider(IDENTITY_JSON, model="claude-opus-4-8")).identify(IMAGE)

        assert identity.model_used == "claude-opus-4-8"

    def test_json_wrapped_in_markdown_fences_is_still_read(self) -> None:
        fenced = f"```json\n{json.dumps(IDENTITY_JSON)}\n```"

        assert _client(FakeProvider(fenced)).identify(IMAGE).brand == "Dell"

    def test_missing_keys_are_read_as_empty(self) -> None:
        """A gateway may not enforce the schema. A missing list is better
        read as empty than as a failed scan."""
        identity = _client(FakeProvider({"brand": "Dell", "confidence": 0.4})).identify(IMAGE)

        assert identity.brand == "Dell"
        assert identity.visible_logos == []


class TestTheQuestion:
    def test_the_image_is_sent_before_the_question(self) -> None:
        provider = FakeProvider(IDENTITY_JSON)

        _client(provider).identify(IMAGE, mime_type="image/png")

        image, question = provider.last.prompt
        assert isinstance(image, ImagePart)
        assert image.data == IMAGE
        assert image.mime_type == "image/png"
        assert isinstance(question, TextPart)
        assert "Do not guess a model number" in question.text

    def test_asks_the_configured_model_for_the_identity_schema(self) -> None:
        provider = FakeProvider(IDENTITY_JSON)

        _client(provider, model="claude-opus-5-5").identify(IMAGE)

        assert provider.last.model == "claude-opus-5-5"
        assert provider.last.schema is IdentityAnswer
        assert provider.last.purpose == "vision"


class TestFailures:
    def test_a_rejected_key_is_reported_as_a_key_problem(self) -> None:
        provider = FakeProvider(LLMAuthError("Anthropic rejected the API key (HTTP 401)"))

        with pytest.raises(VisionAuthError, match="rejected the API key"):
            _client(provider).identify(IMAGE)

    @pytest.mark.parametrize(
        "failure",
        [
            LLMUnavailableError("Anthropic is rate limiting requests"),
            LLMRequestError("Anthropic refused the request for nope (HTTP 404): not found"),
            LLMRefusalError("claude-opus-5-5 declined to answer"),
            LLMOutputError("claude-opus-5-5's answer was cut off"),
        ],
    )
    def test_every_other_provider_failure_ends_identification(self, failure: Exception) -> None:
        """With the provider's own words, which name what to fix."""
        with pytest.raises(IdentificationError, match=re.escape(str(failure))):
            _client(FakeProvider(failure)).identify(IMAGE)

    def test_prose_instead_of_json_is_an_identification_failure(self) -> None:
        with pytest.raises(IdentificationError, match="did not answer with JSON"):
            _client(FakeProvider("It looks like a laptop to me!")).identify(IMAGE)

    def test_an_answer_of_the_wrong_shape_is_an_identification_failure(self) -> None:
        with pytest.raises(IdentificationError, match="unexpected shape"):
            _client(FakeProvider({"brand": ["Dell", "HP"]})).identify(IMAGE)

    def test_no_provider_says_which_setting_is_missing(self) -> None:
        client = VisionClient(None, unavailable="Set BHAU_LLM_PROVIDER")

        with pytest.raises(IdentificationError, match="BHAU_LLM_PROVIDER"):
            client.identify(IMAGE)

    def test_every_failure_is_a_vision_error(self) -> None:
        """The one class the pipeline catches."""
        assert issubclass(VisionAuthError, VisionError)
        assert issubclass(IdentificationError, VisionError)
