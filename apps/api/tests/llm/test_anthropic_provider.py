"""Seam: AnthropicProvider.complete(), through the real SDK.

What this catches: the request body that actually leaves the process --
image blocks, the enforced JSON schema, effort, the refusal fallback -- and
how each kind of response or failure is turned into an ``LLMResult`` or an
``LLMError``. The SDK's HTTP client is given a mock transport, so the SDK's
own request building and error mapping run for real.

What this misses: whether Anthropic accepts the request. The evals cover
that against the live API.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import anthropic
import httpx2
import pytest
from bhau.llm import (
    ImagePart,
    LLMAuthError,
    LLMOutputError,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMUnavailableError,
    TextPart,
)
from bhau.llm.anthropic_provider import REFUSAL_FALLBACK_BETA, AnthropicProvider
from pydantic import BaseModel


class Answer(BaseModel):
    brand: str | None
    confidence: float


def _message(
    text: str = '{"brand": "Dell", "confidence": 0.9}',
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "end_turn",
) -> dict[str, Any]:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 80,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    }


class Recorder:
    """A transport that answers with one canned response and keeps the request."""

    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body if body is not None else _message()
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body, headers={"request-id": "req_123"})

    @property
    def sent(self) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[-1].content)
        return body


def _provider(recorder: Recorder, *, effort: Any = "low") -> AnthropicProvider:
    client = anthropic.Anthropic(
        api_key="sk-ant-test",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(recorder)),
    )
    return AnthropicProvider("sk-ant-test", effort=effort, client=client)


def _request(model: str = "claude-opus-5-5", **overrides: Any) -> LLMRequest:
    fields: dict[str, Any] = {
        "model": model,
        "prompt": [ImagePart(b"jpeg-bytes", "image/jpeg"), TextPart("What is this?")],
        "schema": Answer,
    }
    fields.update(overrides)
    return LLMRequest(**fields)


class TestTheRequest:
    def test_the_image_is_a_base64_block_before_the_text(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request())

        image, text = recorder.sent["messages"][0]["content"]
        assert image == {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.standard_b64encode(b"jpeg-bytes").decode(),
            },
        }
        assert text == {"type": "text", "text": "What is this?"}

    def test_the_schema_is_enforced_as_structured_output(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request())

        output = recorder.sent["output_config"]
        assert output["format"]["type"] == "json_schema"
        schema = output["format"]["schema"]
        assert schema["additionalProperties"] is False
        assert schema["required"] == ["brand", "confidence"]

    def test_effort_is_sent_and_can_be_left_out(self) -> None:
        """Left out for older models, which reject the field."""
        with_effort, without = Recorder(), Recorder()

        _provider(with_effort).complete(_request())
        _provider(without, effort=None).complete(_request(schema=None))

        assert with_effort.sent["output_config"]["effort"] == "low"
        assert "output_config" not in without.sent

    def test_the_system_prompt_is_sent_when_given(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request(system="Be brief."))

        assert recorder.sent["system"] == "Be brief."

    def test_no_sampling_parameters_are_sent(self) -> None:
        """Current Claude models reject temperature and top_p with a 400."""
        recorder = Recorder()

        _provider(recorder).complete(_request())

        assert "temperature" not in recorder.sent
        assert "top_p" not in recorder.sent


class TestRefusalFallback:
    def test_models_that_support_it_get_the_server_side_fallback(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request("claude-opus-5-5"))

        assert recorder.sent["fallbacks"] == "default"
        assert REFUSAL_FALLBACK_BETA in recorder.requests[-1].headers["anthropic-beta"]

    def test_other_models_are_not_sent_a_parameter_they_reject(self) -> None:
        recorder = Recorder(body=_message(model="claude-haiku-5-5"))

        _provider(recorder).complete(_request("claude-haiku-5-5"))

        assert "fallbacks" not in recorder.sent
        assert "anthropic-beta" not in recorder.requests[-1].headers


class TestTheAnswer:
    def test_text_usage_and_model_are_read(self) -> None:
        result = _provider(Recorder()).complete(_request())

        assert json.loads(result.text) == {"brand": "Dell", "confidence": 0.9}
        assert result.provider == "anthropic"
        assert result.model == "claude-opus-5-5"
        assert result.usage.input_tokens == 1200
        assert result.usage.output_tokens == 80
        assert result.request_id == "req_123"

    def test_a_refusal_is_reported_as_one(self) -> None:
        recorder = Recorder(body=_message(text="", stop_reason="refusal"))

        with pytest.raises(LLMRefusalError):
            _provider(recorder).complete(_request())

    def test_an_answer_cut_off_by_the_token_limit_is_not_used(self) -> None:
        recorder = Recorder(body=_message(text='{"brand": "De', stop_reason="max_tokens"))

        with pytest.raises(LLMOutputError, match="cut off"):
            _provider(recorder).complete(_request())

    def test_an_empty_answer_is_not_used(self) -> None:
        with pytest.raises(LLMOutputError, match="empty"):
            _provider(Recorder(body=_message(text="  "))).complete(_request())


def _error(status: int, message: str) -> Recorder:
    return Recorder(status, {"type": "error", "error": {"type": "error", "message": message}})


class TestFailures:
    @pytest.mark.parametrize("status", [401, 403])
    def test_a_rejected_key_names_the_setting(self, status: int) -> None:
        with pytest.raises(LLMAuthError, match="BHAU_LLM_API_KEY"):
            _provider(_error(status, "invalid x-api-key")).complete(_request())

    @pytest.mark.parametrize("status", [429, 500, 529])
    def test_rate_limits_and_outages_are_worth_retrying_later(self, status: int) -> None:
        with pytest.raises(LLMUnavailableError):
            _provider(_error(status, "busy")).complete(_request())

    def test_a_bad_request_carries_the_providers_reason(self) -> None:
        """An unknown model name is a configuration fault; the user needs the
        provider's own words to fix it."""
        recorder = _error(404, "model: claude-nope not found")

        with pytest.raises(LLMRequestError, match="claude-nope not found"):
            _provider(recorder).complete(_request("claude-nope"))

    def test_an_unreachable_api_is_worth_retrying_later(self) -> None:
        def unreachable(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError("connection refused", request=request)

        client = anthropic.Anthropic(
            api_key="sk-ant-test",
            max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(unreachable)),
        )

        with pytest.raises(LLMUnavailableError, match="Could not reach Anthropic"):
            AnthropicProvider("sk-ant-test", client=client).complete(_request())
