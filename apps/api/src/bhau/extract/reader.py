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

from bhau.llm import LLMProvider, LLMRequest, TextPart
from bhau.vision.client import IdentificationError, IdentityAnswer, ProductIdentity, read_identity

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


class TextReader:
    """Identifies a product from text with the configured text model."""

    def __init__(
        self,
        provider: LLMProvider | None,
        model: str = "",
        *,
        unavailable: str = "No model provider is configured",
    ) -> None:
        self._provider = provider
        self._model = model
        self._unavailable = unavailable

    def identify(self, text: str) -> ProductIdentity:
        """Read the main product out of a block of text.

        Raises:
            IdentificationError: no provider, no text, or no usable answer.
            VisionAuthError: the key was rejected.
        """
        if not text or not text.strip():
            raise IdentificationError("There is no text to read the product from")

        if self._provider is None:
            raise IdentificationError(self._unavailable)

        request = LLMRequest(
            model=self._model,
            prompt=[TextPart(_PROMPT.format(text=text.strip()[:MAX_TEXT_CHARS]))],
            schema=IdentityAnswer,
            purpose="reader",
        )
        return _without_repeated_brand(read_identity(self._provider, request))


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
