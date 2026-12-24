"""The shapes every model provider speaks.

The vision, reader and verdict clients describe what they want in these
terms, and a provider translates them into one vendor's API. Keeping the
vendor out of the clients is what lets a deployment move between Anthropic,
OpenAI and a gateway by changing an environment variable, and lets the
observability layer wrap any provider the same way.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    data: bytes
    mime_type: str = "image/jpeg"


Part = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """One question for one model."""

    model: str
    prompt: Sequence[Part]
    system: str | None = None

    schema: type[BaseModel] | None = None
    """The JSON shape the answer must take, where the provider can enforce one.

    Enforcement is best effort across providers, so callers still parse the
    answer defensively. The schema narrows how often that parse fails; it
    does not remove the need for it.
    """

    purpose: str = ""
    """Which stage is asking ("vision", "reader", "verdict"). Carried for
    tracing and cost attribution; providers ignore it."""

    max_tokens: int = 16_000
    """Generous on purpose. Models that think before answering spend part of
    this on thinking, and an answer cut off mid-JSON is a failed scan. Only
    the tokens actually produced are billed."""


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Tokens one request used.

    ``input_tokens`` excludes cached tokens, which are counted separately
    because they are billed at a different rate.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True, slots=True)
class LLMResult:
    """What came back, with what it cost to get it."""

    text: str
    model: str
    """The model that answered, as the provider reports it. Can differ from
    the one requested: a gateway may resolve an alias, and a refusal fallback
    answers on a different model."""

    provider: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: int = 0
    request_id: str | None = None


class LLMProvider(Protocol):
    """Anything that can answer an :class:`LLMRequest`."""

    @property
    def name(self) -> str: ...

    def complete(self, request: LLMRequest) -> LLMResult: ...


class LLMError(Exception):
    """Base class for provider failures. The message is shown to the user,
    so it says what went wrong in terms of the configuration they control."""


class LLMAuthError(LLMError):
    """The key was rejected or lacks access. Retrying cannot help."""


class LLMUnavailableError(LLMError):
    """Rate limited, overloaded, timed out or unreachable, after the SDK's own
    retries. Worth trying again later."""


class LLMRequestError(LLMError):
    """The provider refused the request itself: an unknown model, a feature
    the model does not support, an exhausted balance."""


class LLMRefusalError(LLMError):
    """The model declined to answer."""


class LLMOutputError(LLMError):
    """An answer arrived but cannot be used: empty, cut off, or not the JSON
    that was asked for."""
