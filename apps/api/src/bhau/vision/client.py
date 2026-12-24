"""Identifying a product from a photo.

One request to the configured vision model, asking for a fixed JSON shape.
The provider retries transient failures itself, so a failure that reaches
here is final for this scan, and is reported in terms of the configuration
that caused it.
"""

from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from bhau.llm import ImagePart, LLMAuthError, LLMError, LLMProvider, LLMRequest, TextPart
from bhau.llm.schema import parse_json

logger = logging.getLogger(__name__)

_PROMPT = """\
Identify the product in this image.

Respond with ONLY a JSON object, no prose and no code fences, using exactly \
these keys:

{
  "brand": string or null,
  "product_type": string or null,
  "model_guess": string or null,
  "color": string or null,
  "visible_logos": array of strings,
  "condition": "new" | "used" | "unknown",
  "distinguishing_features": array of strings,
  "confidence": number between 0 and 1
}

Report only what is visible. Do not guess a model number that is not legible \
in the image -- say null instead. An honest null is more useful than a \
plausible invention, because a wrong model number sends the price search after \
the wrong product.
"""


class VisionError(Exception):
    """Base class for identification failures. The pipeline treats any of
    them as "there is nothing to search for"."""


class IdentificationError(VisionError):
    """No usable identification: no provider, a failed request, or an answer
    that could not be read."""


class VisionAuthError(VisionError):
    """The provider rejected the API key. Distinct so it can be reported as a
    configuration fault rather than a problem with the photo."""


class IdentityAnswer(BaseModel):
    """The shape requested from the model. Every key is required, which is
    what structured outputs enforce."""

    brand: str | None
    product_type: str | None
    model_guess: str | None
    color: str | None
    visible_logos: list[str]
    condition: Literal["new", "used", "unknown"]
    distinguishing_features: list[str]
    confidence: float


class ProductIdentity(BaseModel):
    """What the model could tell us about the product.

    Lenient where :class:`IdentityAnswer` is strict: a provider that could not
    enforce the schema may leave keys out, and a missing list is better read
    as empty than as a failed scan.
    """

    brand: str | None = None
    product_type: str | None = None
    model_guess: str | None = None
    color: str | None = None
    visible_logos: list[str] = Field(default_factory=list)
    condition: str = "unknown"
    distinguishing_features: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    model_used: str | None = None
    """Which model produced this. Carried through so a bad answer can be traced
    back to the model that gave it."""


def read_identity(provider: LLMProvider, request: LLMRequest) -> ProductIdentity:
    """Ask, and turn the answer into a :class:`ProductIdentity`.

    Shared by the vision client and the quotation reader, which ask different
    questions for the same answer.
    """
    try:
        result = provider.complete(request)
    except LLMAuthError as exc:
        raise VisionAuthError(str(exc)) from exc
    except LLMError as exc:
        raise IdentificationError(str(exc)) from exc

    try:
        identity = ProductIdentity.model_validate(parse_json(result.text))
    except LLMError as exc:
        raise IdentificationError(str(exc)) from exc
    except ValidationError as exc:
        raise IdentificationError(f"{result.model} answered in an unexpected shape") from exc

    identity.model_used = result.model
    return identity


class VisionClient:
    """Identifies products with the configured vision model."""

    def __init__(
        self,
        provider: LLMProvider | None,
        model: str = "",
        *,
        unavailable: str = "No model provider is configured",
    ) -> None:
        """
        ``unavailable`` is the sentence raised when there is no provider. It
        comes from the configuration check, so it names the setting to fix.
        """
        self._provider = provider
        self._model = model
        self._unavailable = unavailable

    def identify(self, image: bytes, mime_type: str = "image/jpeg") -> ProductIdentity:
        """Identify the product shown in an image.

        Raises:
            VisionAuthError: the key was rejected.
            IdentificationError: anything else that leaves no identification.
        """
        if self._provider is None:
            raise IdentificationError(self._unavailable)

        request = LLMRequest(
            model=self._model,
            # Image first: models read a question about an image better when
            # the image comes before it.
            prompt=[ImagePart(image, mime_type), TextPart(_PROMPT)],
            schema=IdentityAnswer,
            purpose="vision",
        )
        return read_identity(self._provider, request)
