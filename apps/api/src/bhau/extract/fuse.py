"""Reconciling three sources that routinely disagree.

A barcode *knows*, OCR *reads*, and the vision model *guesses*. When they
conflict, the order of precedence decides whether the price search goes after
the right product -- so it is set deliberately here rather than falling out of
whichever source happens to be checked first.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence

from bhau.ocr.barcode import Barcode
from bhau.ocr.tokens import HarvestedTokens
from bhau.vision.client import ProductIdentity

from .query import CONFIRMATION_THRESHOLD, Identifiers, ProductQuery, Variant

logger = logging.getLogger(__name__)

# UPC-A is twelve digits; EAN-13 is thirteen.
_UPC_LENGTH = 12

# Confidence assigned when OCR and the vision model independently agree on a
# model number. Two sources that read the product differently and reached the
# same answer is the strongest evidence available short of a barcode.
_CORROBORATED = 0.95

_NON_ALPHANUMERIC = re.compile(r"[^A-Z0-9]")
_ALPHA_PREFIX = re.compile(r"^([A-Z]+)")
_NUMBER_TOKEN = re.compile(r"\d{3,}")

# A product-line prefix shorter than this carries too little signal to confirm
# that two differently-written models are the same product.
_MIN_PREFIX_LENGTH = 3


def _comparable(value: str | None) -> str:
    """Strip a model string to what a comparison should care about.

    'VOS-3520-I5' and 'vos 3520 i5' are the same model written two ways;
    punctuation and case differences are not disagreements.
    """
    return _NON_ALPHANUMERIC.sub("", (value or "").upper())


def _numeric_cores(value: str | None) -> set[str]:
    """Digit runs long enough to identify a model.

    Taken from the original string, not the squashed form: "Vostro 15 3520"
    collapsed to "VOSTRO153520" would read as the single number 153520.
    Three digits minimum, so a screen size like "15" cannot pass for a model.
    """
    return set(_NUMBER_TOKEN.findall(value or ""))


def _line_prefix(value: str | None) -> str:
    """The leading letters, which name the product line."""
    match = _ALPHA_PREFIX.match(_comparable(value))
    prefix = match.group(1) if match else ""
    return prefix if len(prefix) >= _MIN_PREFIX_LENGTH else ""


def _models_agree(left: str | None, right: str | None) -> bool:
    """Whether two model strings describe the same product.

    Three sources write a model three ways: the label carries a SKU
    ("VOS-3520-I5"), the vision model returns the marketing name
    ("Vostro 15 3520"), and either may be punctuated differently.
    """
    a, b = _comparable(left), _comparable(right)
    if not a or not b:
        return False

    # Punctuation and case differences are not disagreements.
    if a == b or a in b or b in a:
        return True

    # A SKU and a marketing name share a numeric core but little else. The
    # number alone is not enough -- Dell ships both a Vostro 3520 and an
    # Inspiron 3520, which are different machines at different prices -- so the
    # product line has to be compatible too.
    if not _numeric_cores(left) & _numeric_cores(right):
        return False

    prefix_a, prefix_b = _line_prefix(left), _line_prefix(right)
    if not prefix_a or not prefix_b:
        return False

    return prefix_a.startswith(prefix_b) or prefix_b.startswith(prefix_a)


def _product_identifiers(barcodes: Iterable[Barcode]) -> Identifiers:
    """Take the first genuine product code, ignoring everything else.

    QR and DataMatrix symbols on packaging carry marketing URLs and batch
    references. One promoted to an identifier would pin the whole comparison
    to whatever the manufacturer printed on the box.
    """
    for code in barcodes:
        if not code.is_product_code:
            continue
        if len(code.value) == _UPC_LENGTH:
            return Identifiers(upc=code.value)
        return Identifiers(ean=code.value)
    return Identifiers()


def _keywords(identity: ProductIdentity, brand: str | None, model: str | None) -> list[str]:
    """Extra terms worth adding to a search.

    Anything already carried by the brand or model fields is dropped: repeating
    them skews later relevance scoring toward terms the query already states.
    """
    carried = {_comparable(brand), _comparable(model)} - {""}

    out: list[str] = []
    seen: set[str] = set()

    for term in (*identity.visible_logos, *identity.distinguishing_features):
        key = _comparable(term)
        if not key or key in carried or key in seen:
            continue
        seen.add(key)
        out.append(term)

    return out


def fuse(
    identity: ProductIdentity,
    tokens: HarvestedTokens | None = None,
    barcodes: Sequence[Barcode] = (),
) -> ProductQuery:
    """Combine vision, OCR and barcode output into one searchable query."""
    tokens = tokens or HarvestedTokens()

    identifiers = _product_identifiers(barcodes)

    ocr_model = tokens.model_numbers[0] if tokens.model_numbers else None
    seen_model = identity.model_guess

    # OCR wins when the two disagree.
    #
    # OCR reads characters actually printed on the product. The vision model
    # infers from appearance and will produce a plausible model number that was
    # never there. A wrong model number is the worst failure in the pipeline --
    # it sends the search confidently after a different product -- so the
    # source that is reading rather than inferring takes precedence.
    model = ocr_model or seen_model

    confidence: dict[str, float] = {}
    uncertain: list[str] = []

    if ocr_model and seen_model:
        if _models_agree(ocr_model, seen_model):
            confidence["model"] = _CORROBORATED
        else:
            # Both sources produced a model number and they do not match. One
            # of them is wrong and we cannot tell which, so the user decides.
            confidence["model"] = 0.4
            uncertain.append("model")
            logger.info(
                "model number conflict: OCR read %r, vision guessed %r", ocr_model, seen_model
            )
    elif model:
        confidence["model"] = 0.8 if ocr_model else identity.confidence
    else:
        uncertain.append("model")

    if identity.brand:
        confidence["brand"] = identity.confidence
        if identity.confidence < CONFIRMATION_THRESHOLD:
            uncertain.append("brand")
    else:
        uncertain.append("brand")

    return ProductQuery(
        brand=identity.brand,
        model=model,
        category=identity.product_type,
        condition=identity.condition,
        variant=Variant(
            # Memory and storage come from OCR alone: a vision model cannot
            # see how much RAM a machine has, but it is printed on the sticker.
            ram=tokens.ram,
            storage=tokens.storage,
            cpu=tokens.cpu,
            color=identity.color,
        ),
        identifiers=identifiers,
        keywords=_keywords(identity, identity.brand, model),
        confidence=confidence,
        uncertain_fields=uncertain,
        observed_prices_npr=list(tokens.prices_npr),
    )
