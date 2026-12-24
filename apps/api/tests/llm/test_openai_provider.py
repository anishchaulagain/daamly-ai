"""Seam: OpenAIProvider.complete(), through the real SDK.

What this catches: the Chat Completions body for OpenAI and for a gateway,
which differ in how JSON is asked for, and how responses and failures map
onto ``LLMResult`` and ``LLMError``.

What this misses: whether a given gateway model honours the request. The
evals cover that against a live endpoint.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx2
import openai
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
from bhau.llm.openai_provider import JsonMode, OpenAIProvider
from pydantic import BaseModel


class _Answer(BaseModel):
    brand: str | None


def _completion(
    content: str | None = '{"brand": "Dell"}',
    *,
    finish_reason: str = "stop",
    refusal: str | None = None,
    model: str = "gpt-test",
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content, "refusal": refusal},
            }
        ],
        "usage": {
            "prompt_tokens": 900,
            "completion_tokens": 40,
            "total_tokens": 940,
            "prompt_tokens_details": {"cached_tokens": 128},
        },
    }


class Recorder:
    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = body if body is not None else _completion()
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(self.status, json=self.body, headers={"x-request-id": "req_abc"})

    @property
    def sent(self) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[-1].content)
        return body


def _provider(
    recorder: Recorder, *, name: str = "openai", json_mode: JsonMode = "schema"
) -> OpenAIProvider:
    client = openai.OpenAI(
        api_key="sk-test",
        base_url="https://gateway.example/v1",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(recorder)),
    )
    return OpenAIProvider("sk-test", name=name, json_mode=json_mode, client=client)


def _request(**overrides: Any) -> LLMRequest:
    fields: dict[str, Any] = {
        "model": "gpt-test",
        "prompt": [ImagePart(b"jpeg-bytes"), TextPart("What is this?")],
        "schema": _Answer,
    }
    fields.update(overrides)
    return LLMRequest(**fields)


class TestTheRequest:
    def test_the_image_is_a_data_url(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request())

        image, text = recorder.sent["messages"][0]["content"]
        encoded = base64.standard_b64encode(b"jpeg-bytes").decode()
        assert image == {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
        }
        assert text == {"type": "text", "text": "What is this?"}

    def test_text_only_prompts_are_sent_as_a_plain_string(self) -> None:
        """Some models behind a gateway accept only a string as content."""
        recorder = Recorder()

        _provider(recorder).complete(_request(prompt=[TextPart("a"), TextPart("b")]))

        assert recorder.sent["messages"][0]["content"] == "a\n\nb"

    def test_the_system_prompt_comes_first(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request(system="Be brief."))

        assert recorder.sent["messages"][0] == {"role": "system", "content": "Be brief."}

    def test_openai_is_asked_for_a_strict_schema(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request())

        response_format = recorder.sent["response_format"]
        assert response_format["type"] == "json_schema"
        assert response_format["json_schema"]["name"] == "Answer"
        assert response_format["json_schema"]["strict"] is True
        assert response_format["json_schema"]["schema"]["additionalProperties"] is False

    def test_a_gateway_is_asked_only_for_a_json_object(self) -> None:
        """A gateway may route to a model without schema support, which
        would reject a strict schema outright."""
        recorder = Recorder()

        _provider(recorder, name="gateway", json_mode="object").complete(_request())

        assert recorder.sent["response_format"] == {"type": "json_object"}

    def test_no_schema_means_no_response_format(self) -> None:
        recorder = Recorder()

        _provider(recorder).complete(_request(schema=None))

        assert "response_format" not in recorder.sent


class TestTheAnswer:
    def test_text_usage_and_model_are_read(self) -> None:
        result = _provider(Recorder(), name="gateway").complete(_request())

        assert result.text == '{"brand": "Dell"}'
        assert result.provider == "gateway"
        assert result.model == "gpt-test"
        # 900 prompt tokens, 128 of them cached: 772 at the full input rate.
        assert result.usage.input_tokens == 772
        assert result.usage.output_tokens == 40
        assert result.usage.cache_read_tokens == 128

    def test_a_refusal_is_reported_as_one(self) -> None:
        recorder = Recorder(body=_completion(content=None, refusal="I can't help with that."))

        with pytest.raises(LLMRefusalError):
            _provider(recorder).complete(_request())

    def test_a_content_filter_stop_is_a_refusal(self) -> None:
        recorder = Recorder(body=_completion(content="", finish_reason="content_filter"))

        with pytest.raises(LLMRefusalError):
            _provider(recorder).complete(_request())

    def test_an_answer_cut_off_by_the_token_limit_is_not_used(self) -> None:
        recorder = Recorder(body=_completion(content='{"bra', finish_reason="length"))

        with pytest.raises(LLMOutputError, match="cut off"):
            _provider(recorder).complete(_request())

    def test_an_empty_answer_is_not_used(self) -> None:
        with pytest.raises(LLMOutputError, match="empty"):
            _provider(Recorder(body=_completion(content=None))).complete(_request())


def _error(status: int, message: str) -> Recorder:
    return Recorder(status, {"error": {"message": message, "type": "error"}})


class TestFailures:
    def test_a_rejected_key_names_the_setting(self) -> None:
        with pytest.raises(LLMAuthError, match="BHAU_LLM_API_KEY"):
            _provider(_error(401, "Incorrect API key")).complete(_request())

    def test_a_gateway_failure_says_it_was_the_gateway(self) -> None:
        with pytest.raises(LLMAuthError, match="The gateway rejected"):
            _provider(_error(401, "no"), name="gateway").complete(_request())

    @pytest.mark.parametrize("status", [429, 502, 503])
    def test_rate_limits_and_outages_are_worth_retrying_later(self, status: int) -> None:
        with pytest.raises(LLMUnavailableError):
            _provider(_error(status, "busy")).complete(_request())

    def test_a_bad_request_carries_the_providers_reason(self) -> None:
        recorder = _error(400, "gpt-nope is not a valid model ID")

        with pytest.raises(LLMRequestError, match="not a valid model ID"):
            _provider(recorder).complete(_request(model="gpt-nope"))
