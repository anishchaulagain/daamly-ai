"""OpenAI, and any gateway that speaks its Chat Completions API.

One adapter covers both, because OpenRouter, LiteLLM, Vercel AI Gateway and
Cloudflare AI Gateway all accept the same request with a different base URL.
They differ in one way that matters here: OpenAI itself enforces a strict JSON
schema, while a gateway may route to a model that does not support one and
reject the request. So the gateway asks only for "some JSON object", which
nearly every model honours, and the answer is parsed defensively either way.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Literal

import openai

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

JsonMode = Literal["schema", "object"]


class OpenAIProvider:
    """Answers :class:`LLMRequest` with Chat Completions."""

    def __init__(
        self,
        api_key: str,
        *,
        name: str = "openai",
        base_url: str | None = None,
        json_mode: JsonMode = "schema",
        timeout: float = 60.0,
        max_retries: int = 2,
        client: openai.OpenAI | None = None,
    ) -> None:
        """
        ``name`` labels this provider in errors and usage records, so a
        gateway reads as "gateway" rather than as OpenAI. ``client`` is for
        tests.
        """
        self.name = name
        self._json_mode = json_mode
        self._client = client or openai.OpenAI(
            api_key=api_key,
            base_url=base_url or None,
            timeout=timeout,
            max_retries=max_retries,
        )

    def complete(self, request: LLMRequest) -> LLMResult:
        params = self._params(request)
        label = "OpenAI" if self.name == "openai" else f"The {self.name}"
        started = time.perf_counter()

        try:
            response: Any = self._client.chat.completions.create(**params)
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise LLMAuthError(
                f"{label} rejected the API key (HTTP {exc.status_code}). Check BHAU_LLM_API_KEY."
            ) from exc
        except openai.RateLimitError as exc:
            raise LLMUnavailableError(
                f"{label} is rate limiting requests; try again shortly"
            ) from exc
        except openai.APIConnectionError as exc:
            raise LLMUnavailableError(f"Could not reach {label.lower()}: {exc}") from exc
        except openai.APIStatusError as exc:
            if exc.status_code >= 500:
                raise LLMUnavailableError(
                    f"{label} is unavailable (HTTP {exc.status_code}); try again shortly"
                ) from exc
            raise LLMRequestError(
                f"{label} refused the request for {request.model} "
                f"(HTTP {exc.status_code}): {exc.message}"
            ) from exc

        latency_ms = round((time.perf_counter() - started) * 1000)
        model = response.model or request.model

        if not response.choices:
            raise LLMOutputError(f"{model} returned no answer")
        choice = response.choices[0]

        if getattr(choice.message, "refusal", None) or choice.finish_reason == "content_filter":
            raise LLMRefusalError(f"{model} declined to answer")
        if choice.finish_reason == "length":
            raise LLMOutputError(f"{model}'s answer was cut off before it finished")

        text = choice.message.content or ""
        if not text.strip():
            raise LLMOutputError(f"{model} returned an empty answer")

        return LLMResult(
            text=text,
            model=model,
            provider=self.name,
            usage=_usage(response.usage),
            latency_ms=latency_ms,
            request_id=getattr(response, "_request_id", None),
        )

    def _params(self, request: LLMRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": _content(request.prompt)})

        params: dict[str, Any] = {"model": request.model, "messages": messages}

        if request.schema is not None:
            if self._json_mode == "schema":
                params["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": request.schema.__name__.strip("_") or "answer",
                        "schema": strict_schema(request.schema),
                        "strict": True,
                    },
                }
            else:
                params["response_format"] = {"type": "json_object"}

        return params


def _content(prompt: Any) -> str | list[dict[str, Any]]:
    """Plain text when there is no image.

    Some models behind a gateway accept only a string as message content, so
    the list form is kept for the requests that need it.
    """
    if all(isinstance(part, TextPart) for part in prompt):
        return "\n\n".join(part.text for part in prompt)
    return [_part(part) for part in prompt]


def _part(part: TextPart | ImagePart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    encoded = base64.standard_b64encode(part.data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:{part.mime_type};base64,{encoded}"}}


def _usage(usage: Any) -> TokenUsage:
    if usage is None:
        return TokenUsage()
    details = getattr(usage, "prompt_tokens_details", None)
    cached = (getattr(details, "cached_tokens", None) or 0) if details else 0
    # OpenAI counts cached tokens inside prompt_tokens; Anthropic reports
    # them separately. Normalised to Anthropic's shape so one price formula
    # fits both: input_tokens is what was billed at the full input rate.
    return TokenUsage(
        input_tokens=max((usage.prompt_tokens or 0) - cached, 0),
        output_tokens=usage.completion_tokens or 0,
        cache_read_tokens=cached,
    )
