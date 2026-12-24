"""A model provider that answers from a script.

The vision, reader and verdict clients are tested against this rather than
an HTTP mock: what they own is the question they ask and what they make of
the answer. How a question becomes an HTTP request is the providers' job,
and the provider tests cover it against the real SDKs.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from bhau.llm import LLMRequest, LLMResult, TokenUsage

Answer = str | dict[str, Any] | Exception


class FakeProvider:
    """Answers each request with the next scripted answer.

    A dict is sent as JSON, a string as-is, and an exception is raised. Every
    request is kept, so a test can assert what was asked.
    """

    name = "fake"

    def __init__(self, *answers: Answer, model: str = "fake-model") -> None:
        self._answers = list(answers)
        self._model = model
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        if not self._answers:
            raise AssertionError("the provider was asked more often than the test expected")

        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer

        text = answer if isinstance(answer, str) else json.dumps(answer)
        return LLMResult(
            text=text,
            model=self._model,
            provider=self.name,
            usage=TokenUsage(input_tokens=100, output_tokens=20),
        )

    @property
    def last(self) -> LLMRequest:
        return self.requests[-1]


def prompt_text(request: LLMRequest) -> str:
    """Every text part of a request, joined."""
    return "\n".join(getattr(part, "text", "") for part in request.prompt)


Handler = Callable[[LLMRequest], LLMResult]
