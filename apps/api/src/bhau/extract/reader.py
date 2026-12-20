"""Reading the product out of text, when there is no picture to look at.

A PDF quotation with a text layer skips the vision model, rightly -- there is
nothing to see, and the text is a better description than any model could
infer from a rendered page. But until this module existed nothing read that
text for the product itself. The token harvester finds capacities and prices,
and it finds model numbers shaped like SKUs, but "Item: Dell Vostro 15 3520
Laptop" contains no SKU. Brand and model came only from the vision model, so a
quotation that said exactly what it was for produced a query with neither, and
the scan stopped before searching.

This is the text-model half of Stage 3 the plan describes. It returns the
same ``ProductIdentity`` the vision model does, so everything downstream --
fusion with OCR tokens, confidence, the confirmation pause -- applies to a
quotation exactly as it does to a photograph.

It spends one model request, and only on the path where vision spent none, so
a scan still costs at most the two the quota reserves.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import httpx
from pydantic import ValidationError

from bhau.vision.client import (
    OPENROUTER_BASE_URL,
    ModelResolver,
    ProductIdentity,
    VisionAuthError,
    VisionError,
    _extract_json,
)

logger = logging.getLogger(__name__)

# Statuses that say "this model will not answer, try another". Same set as
# the other OpenRouter clients: none of them says anything about the text.
_FAILOVER_STATUSES = frozenset({402, 404, 408, 429, 500, 502, 503, 504})

# How much text is sent. A quotation is a page; a scanned catalogue is not,
# and the product being quoted is almost always near the top.
MAX_TEXT_CHARS = 4_000

_PROMPT = """\
Below is text from a shop quotation, receipt or listing in Nepal. Identify the \
main product being sold or quoted.

Respond with ONLY a JSON object, no prose and no code fences:

{{
  "brand": string or null,
  "product_type": string or null,      // e.g. "laptop", "smartphone"
  "model_guess": string or null,       // the model name WITHOUT the brand
  "color": string or null,
  "visible_logos": [],
  "condition": "new" | "used" | "unknown",
  "distinguishing_features": array of strings,  // e.g. processor, screen size
  "confidence": number between 0 and 1
}}

Rules:
- If several items are listed, choose the main product, not accessories, \
delivery, or service charges.
- Copy the model name as written. Never invent a model number the text does \
not contain -- say null instead. A wrong model sends the price search after a \
different product, which is worse than asking the user.
- Ignore PAN, VAT, bill, phone and invoice numbers.

Text:
{text}
"""


class NoReaderModelAvailableError(VisionError):
    """Every candidate model refused or failed.

    A ``VisionError`` because to the pipeline it is the same failure:
    identification did not happen, and there is nothing to search for.
    """


class _ModelRefusedError(Exception):
    """Internal: this model did not answer, try the next one."""


class TextReader:
    """Identifies a product from text, trying models in preference order."""

    def __init__(
        self,
        api_key: str,
        models: Sequence[str] = (),
        http: httpx.Client | None = None,
        *,
        registry: ModelResolver | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._api_key = api_key
        self._models = list(models)
        self._registry = registry
        self._http = http or httpx.Client(base_url=OPENROUTER_BASE_URL, timeout=timeout)

    def identify(self, text: str) -> ProductIdentity:
        """Read the main product out of a block of text.

        Raises:
            NoReaderModelAvailableError: no key, no models, empty text, or
                every model failed.
            VisionAuthError: the key was rejected.
        """
        if not text or not text.strip():
            raise NoReaderModelAvailableError("There is no text to read the product from")

        if not self._api_key:
            raise NoReaderModelAvailableError(
                "No OpenRouter API key is configured, so the quotation cannot be read"
            )

        models = self._registry.models() if self._registry is not None else list(self._models)
        if not models:
            raise NoReaderModelAvailableError("No text models are configured")

        prompt = _PROMPT.format(text=text.strip()[:MAX_TEXT_CHARS])
        failures: list[str] = []

        for model in models:
            try:
                identity = self._ask(model, prompt)
            except _ModelRefusedError as refusal:
                logger.info("reader model %s unavailable: %s", model, refusal)
                failures.append(f"{model} ({refusal})")
                continue

            identity.model_used = model
            return identity

        raise NoReaderModelAvailableError("Every text model failed: " + "; ".join(failures))

    def _ask(self, model: str, prompt: str) -> ProductIdentity:
        try:
            response = self._http.post(
                "/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    # Extraction, not composition: the answer is in the text.
                    "temperature": 0,
                },
            )
        except httpx.HTTPError as exc:
            raise _ModelRefusedError(f"transport error: {exc}") from exc

        if response.status_code in (401, 403):
            raise VisionAuthError(f"OpenRouter rejected the API key (HTTP {response.status_code})")

        if response.status_code in _FAILOVER_STATUSES or response.status_code >= 400:
            # A 400 is failed over here rather than raised, unlike the vision
            # client: a text model rejecting a request is far more often a
            # model-specific quirk (no json mode, context limit) than a
            # malformed request every model would refuse.
            raise _ModelRefusedError(f"HTTP {response.status_code}")

        try:
            content = response.json()["choices"][0]["message"]["content"]
            identity = ProductIdentity.model_validate(_extract_json(content))
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise _ModelRefusedError(f"unparseable answer: {exc}") from exc

        return _without_repeated_brand(identity)


def _without_repeated_brand(identity: ProductIdentity) -> ProductIdentity:
    """Drop a brand the model repeated at the front of the model name.

    The prompt asks for the model without the brand and models comply about
    half the time. Left in, "Dell" + "Dell Vostro 15 3520" makes the brand
    look like part of the model to every matcher downstream.
    """
    brand = (identity.brand or "").strip()
    model = (identity.model_guess or "").strip()

    if brand and model.lower().startswith(brand.lower() + " "):
        identity.model_guess = model[len(brand) :].strip()

    return identity
