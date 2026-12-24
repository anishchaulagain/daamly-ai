"""Claude, through the official Anthropic SDK.

Structured output is enforced with ``output_config.format``, so the answer is
schema-valid JSON rather than JSON the prompt merely asked for. Effort is set
low by default: identifying a product and explaining a finished table are
extraction and summary, not open-ended reasoning, and lower effort answers
sooner for less.

On the models that support it, a request the model declines on safety
grounds is re-run server-side on a fallback model (``fallbacks="default"``)
instead of failing the scan. Product photos almost never trip that, but a
classifier false positive should cost a slower answer, not a lost one.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Literal

import anthropic

from .schema import strict_schema
from .types import (
    ImagePart,
    LLMAuthError,
    LLMOutputError,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMUnavailableError,
    TextPart,
    TokenUsage,
)

Effort = Literal["low", "medium", "high", "xhigh", "max"]

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Models that accept server-side refusal fallbacks. Others reject the
# parameter, so it is sent only to these.
REFUSAL_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)


class AnthropicProvider:
    """Answers :class:`LLMRequest` with the Messages API."""

    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str | None = None,
        effort: Effort | None = "low",
        timeout: float = 60.0,
        max_retries: int = 2,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        """
        ``effort`` is omitted from requests when ``None``, for models that do
        not accept it. ``client`` is for tests.
        """
        self._effort = effort
        self._client = client or anthropic.Anthropic(
            api_key=api_key,
            base_url=base_url or None,
            timeout=timeout,
            max_retries=max_retries,
        )

    def complete(self, request: LLMRequest) -> LLMResult:
        params = self._params(request)
        started = time.perf_counter()

        try:
            if request.model in REFUSAL_FALLBACK_MODELS:
                message: Any = self._client.beta.messages.create(
                    **params, betas=[REFUSAL_FALLBACK_BETA], fallbacks="default"
                )
            else:
                message = self._client.messages.create(**params)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise LLMAuthError(
                f"Anthropic rejected the API key (HTTP {exc.status_code}). Check BHAU_LLM_API_KEY."
            ) from exc
        except anthropic.RateLimitError as exc:
            raise LLMUnavailableError(
                "Anthropic is rate limiting requests; try again shortly"
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError(f"Could not reach Anthropic: {exc}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise LLMUnavailableError(
                    f"Anthropic is unavailable (HTTP {exc.status_code}); try again shortly"
                ) from exc
            raise LLMRequestError(
                f"Anthropic refused the request for {request.model} "
                f"(HTTP {exc.status_code}): {exc.message}"
            ) from exc

        latency_ms = round((time.perf_counter() - started) * 1000)

        if message.stop_reason == "refusal":
            raise LLMRefusalError(f"{message.model} declined to answer")
        if message.stop_reason == "max_tokens":
            raise LLMOutputError(f"{message.model}'s answer was cut off before it finished")

        text = "".join(block.text for block in message.content if block.type == "text")
        if not text.strip():
            raise LLMOutputError(f"{message.model} returned an empty answer")

        usage = message.usage
        return LLMResult(
            text=text,
            model=message.model,
            provider=self.name,
            usage=TokenUsage(
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
            ),
            latency_ms=latency_ms,
            request_id=getattr(message, "_request_id", None),
        )

    def _params(self, request: LLMRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [{"role": "user", "content": [_block(part) for part in request.prompt]}],
        }
        if request.system:
            params["system"] = request.system

        output_config: dict[str, Any] = {}
        if self._effort:
            output_config["effort"] = self._effort
        if request.schema is not None:
            output_config["format"] = {
                "type": "json_schema",
                "schema": strict_schema(request.schema),
            }
        if output_config:
            params["output_config"] = output_config

        return params


def _block(part: TextPart | ImagePart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": part.mime_type,
            "data": base64.standard_b64encode(part.data).decode(),
        },
    }
