"""OpenRouter client for product identification.

The design assumption here is that any individual model call will fail
routinely rather than exceptionally. On OpenRouter's free tier the daily cap
is 50 requests, models disappear between catalog refreshes, and 429 is an
ordinary Tuesday. So failover is the main path, not an error path: a model
that refuses is a signal to try the next one, never a reason to fail the scan.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Sequence
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Status codes that mean "this model will not answer, try another".
#
# 429 rate limited, 402 out of credit, 404 model withdrawn, 5xx upstream fault.
# None of these say anything about the image, so another model may well succeed.
_FAILOVER_STATUSES = frozenset({402, 404, 408, 429, 500, 502, 503, 504})

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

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


class ModelResolver(Protocol):
    """Anything that can name the models worth trying, best first."""

    def models(self, *, force_refresh: bool = False) -> list[str]: ...


class VisionError(Exception):
    """Base class for vision stage failures."""


class NoVisionModelAvailableError(VisionError):
    """Every candidate model refused or failed."""


class VisionAuthError(VisionError):
    """The API key was rejected.

    Raised immediately rather than failing over. Every model shares the same
    credential, so retrying them all wastes attempts and reports 'every vision
    model failed' when the real fault is one wrong environment variable.
    """


class ProductIdentity(BaseModel):
    """What the vision model could tell us about the product."""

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


def _extract_json(content: str) -> dict[str, object]:
    """Pull a JSON object out of a model's reply.

    Models wrap JSON in markdown fences constantly, whatever the prompt asks
    for. Stripping them is cheaper than failing over to another model and
    spending a second request from the daily allowance.
    """
    fenced = _JSON_FENCE.search(content)
    if fenced:
        content = fenced.group(1)

    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected a JSON object, got {type(parsed).__name__}")
    return parsed


class VisionClient:
    """Identifies products by calling vision models in preference order."""

    def __init__(
        self,
        api_key: str,
        models: Sequence[str] = (),
        http: httpx.Client | None = None,
        *,
        registry: ModelResolver | None = None,
        timeout: float = 60.0,
    ) -> None:
        """
        ``registry`` resolves the model list at call time instead of freezing
        it here. Free model IDs churn -- one of the two this previously
        hardcoded stopped existing and every request to it returned 400 -- so
        a list fixed at construction goes stale inside a running process.
        """
        self._api_key = api_key
        self._models = list(models)
        self._registry = registry
        self._http = http or httpx.Client(base_url=OPENROUTER_BASE_URL, timeout=timeout)

    def identify(self, image: bytes, mime_type: str = "image/jpeg") -> ProductIdentity:
        """Identify the product shown in an image.

        Tries each configured model in order, moving on whenever one refuses.

        Raises:
            NoVisionModelAvailableError: no model produced a usable answer.
        """
        models = self._candidates()

        if not self._api_key:
            # Without this the request goes out with "Bearer " and httpx
            # rejects it as a malformed header -- so a missing environment
            # variable surfaces to the user as an illegal header value
            # rather than as a missing environment variable.
            raise NoVisionModelAvailableError(
                "No OpenRouter API key is configured, so products cannot be identified"
            )

        if not models:
            raise NoVisionModelAvailableError("No vision models are configured")

        data_url = f"data:{mime_type};base64,{base64.b64encode(image).decode()}"
        failures: list[str] = []

        for model in models:
            try:
                identity = self._ask(model, data_url)
            except _ModelRefusedError as refusal:
                logger.info("vision model %s unavailable: %s", model, refusal)
                failures.append(f"{model} ({refusal})")
                continue

            identity.model_used = model
            return identity

        raise NoVisionModelAvailableError("Every vision model failed: " + "; ".join(failures))

    def _candidates(self) -> list[str]:
        """The models to try, newest answer first.

        The registry caches its catalogue, so this is a dictionary lookup on
        all but the first call after its TTL expires.
        """
        return self._registry.models() if self._registry is not None else list(self._models)

    def _ask(self, model: str, data_url: str) -> ProductIdentity:
        try:
            response = self._http.post(
                "/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": _PROMPT},
                                {"type": "image_url", "image_url": {"url": data_url}},
                            ],
                        }
                    ],
                    # Asked for explicitly, but never relied upon: support is
                    # uneven across free models, so the reply is parsed
                    # defensively regardless.
                    "response_format": {"type": "json_object"},
                },
            )
        except httpx.HTTPError as exc:
            raise _ModelRefusedError(f"transport error: {exc}") from exc

        # Distinguish "this model won't answer" from "nothing will answer".
        # Only the former is worth another attempt.
        if response.status_code in (401, 403):
            raise VisionAuthError(f"OpenRouter rejected the API key (HTTP {response.status_code})")

        if response.status_code in _FAILOVER_STATUSES:
            raise _ModelRefusedError(f"HTTP {response.status_code}")

        if response.status_code >= 400:
            # Failed over rather than raised. This used to stop the scan, on
            # the reasoning that another model would reject an identical
            # request identically. Live traffic disproved that twice: a free
            # model id that had stopped existing, and a music model that
            # refused because it wanted to output audio. Both were one
            # model's problem, and the next model answered. A request every
            # model rejects still ends the scan -- once the list runs out.
            raise _ModelRefusedError(f"HTTP {response.status_code}: {response.text[:200]}")

        try:
            content = response.json()["choices"][0]["message"]["content"]
            return ProductIdentity.model_validate(_extract_json(content))
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            # A model that answers in prose is not usable for this, but the
            # next one may well be.
            raise _ModelRefusedError(f"unparseable answer: {exc}") from exc


class _ModelRefusedError(Exception):
    """Internal: this model did not answer, try the next one."""
