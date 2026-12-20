"""Stage output, to JSON and back.

Written out by hand rather than reached for with ``dataclasses.asdict``, for
one reason: these payloads outlive the code that wrote them. A scan stored
this morning is read back this afternoon by a process that has been
redeployed, and a field renamed in between would turn every stored scan into a
``TypeError`` at the point of reuse -- which is exactly when the cache is
meant to be saving a request.

So the stored shape is stated explicitly and separately from the dataclass.
Renaming a field now forces a decision here about what to do with the rows
already written, instead of making it silently and badly.

Decoding is lenient in one direction only. Unknown keys are ignored, so a
payload written by a newer version can still be read by an older one, and
missing keys fall back to the dataclass default. Nothing is invented: a
payload that cannot produce a usable object raises rather than returning a
half-built one, because a half-built ProductQuery searches for the wrong
product.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bhau.extract.query import Identifiers, ProductQuery, Variant
from bhau.ocr.text import OcrResult, TextLine
from bhau.reason.verdict import Verdict
from bhau.search.listing import Channel, Condition, Listing
from bhau.vision.client import ProductIdentity


class PayloadError(ValueError):
    """A stored payload could not be read back.

    Treated as a cache miss by the pipeline rather than as a scan failure: the
    work can always be redone, and redoing it costs less than serving a
    mangled answer.
    """


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- Stage 1: vision -------------------------------------------------------


def identity_to_payload(identity: ProductIdentity) -> dict[str, Any]:
    return identity.model_dump(mode="json")


def identity_from_payload(payload: dict[str, Any]) -> ProductIdentity:
    # Every field of ProductIdentity has a default, so pydantic accepts any
    # dict at all and returns an *empty* identity. That is the worst possible
    # outcome here: the pipeline would search on nothing and return prices for
    # nothing in particular, where redoing the call costs one request and
    # answers correctly. A payload carrying none of this type's fields is not
    # a payload of this type.
    if not payload.keys() & set(ProductIdentity.model_fields):
        raise PayloadError("vision payload has none of a product identity's fields")

    try:
        return ProductIdentity.model_validate(payload)
    except Exception as exc:
        raise PayloadError(f"unreadable vision payload: {exc}") from exc


# --- Stage 2: OCR ----------------------------------------------------------


def ocr_to_payload(result: OcrResult) -> dict[str, Any]:
    return {
        "text": result.text,
        "discarded_lines": result.discarded_lines,
        "lines": [
            {
                "text": line.text,
                "confidence": line.confidence,
                "top": line.top,
                "left": line.left,
            }
            for line in result.lines
        ],
    }


def ocr_from_payload(payload: dict[str, Any]) -> OcrResult:
    raw = payload.get("lines")
    lines = tuple(
        TextLine(
            text=str(line.get("text", "")),
            confidence=float(line.get("confidence", 0.0)),
            top=int(line.get("top", 0)),
            left=int(line.get("left", 0)),
        )
        for line in (raw if isinstance(raw, list) else [])
        if isinstance(line, dict)
    )

    return OcrResult(
        lines=lines,
        discarded_lines=int(payload.get("discarded_lines", 0)),
        text=str(payload.get("text", "")),
    )


# --- Stage 3: the product query -------------------------------------------


def query_to_payload(query: ProductQuery) -> dict[str, Any]:
    return {
        "brand": query.brand,
        "model": query.model,
        "category": query.category,
        "condition": query.condition,
        "variant": {
            "storage": query.variant.storage,
            "ram": query.variant.ram,
            "color": query.variant.color,
            "size": query.variant.size,
            "cpu": query.variant.cpu,
        },
        "identifiers": {
            "ean": query.identifiers.ean,
            "upc": query.identifiers.upc,
            "mpn": query.identifiers.mpn,
        },
        "keywords": list(query.keywords),
        "confidence": dict(query.confidence),
        "uncertain_fields": list(query.uncertain_fields),
        "observed_prices_npr": list(query.observed_prices_npr),
    }


def query_from_payload(payload: dict[str, Any]) -> ProductQuery:
    variant = payload.get("variant") or {}
    identifiers = payload.get("identifiers") or {}

    if not isinstance(variant, dict) or not isinstance(identifiers, dict):
        raise PayloadError("product query payload is malformed")

    return ProductQuery(
        brand=_text(payload.get("brand")),
        model=_text(payload.get("model")),
        category=_text(payload.get("category")),
        condition=str(payload.get("condition") or "unknown"),
        variant=Variant(
            storage=_text(variant.get("storage")),
            ram=_text(variant.get("ram")),
            color=_text(variant.get("color")),
            size=_text(variant.get("size")),
            cpu=_text(variant.get("cpu")),
        ),
        identifiers=Identifiers(
            ean=_text(identifiers.get("ean")),
            upc=_text(identifiers.get("upc")),
            mpn=_text(identifiers.get("mpn")),
        ),
        keywords=[str(word) for word in payload.get("keywords") or []],
        confidence={
            str(field): float(score) for field, score in (payload.get("confidence") or {}).items()
        },
        uncertain_fields=[str(field) for field in payload.get("uncertain_fields") or []],
        observed_prices_npr=[
            price for price in payload.get("observed_prices_npr") or [] if _int(price) is not None
        ],
    )


# --- Stage 4: listings -----------------------------------------------------


def listing_to_payload(listing: Listing) -> dict[str, Any]:
    return {
        "url": listing.url,
        "title": listing.title,
        "store": listing.store,
        "price_npr": listing.price_npr,
        "ean": listing.ean,
        "condition": listing.condition.value,
        "channel": listing.channel.value,
        "seller": listing.seller,
        "shipping_npr": listing.shipping_npr,
        "in_stock": listing.in_stock,
        "warranty": listing.warranty,
        "observed_at": listing.observed_at.isoformat(),
    }


def listing_from_payload(payload: dict[str, Any]) -> Listing:
    url = _text(payload.get("url"))
    if url is None:
        # A listing with no URL cannot be linked out to, which is the one
        # thing every row has to be able to do.
        raise PayloadError("listing payload has no url")

    return Listing(
        url=url,
        title=str(payload.get("title") or ""),
        store=str(payload.get("store") or ""),
        price_npr=_int(payload.get("price_npr")),
        ean=_text(payload.get("ean")),
        condition=_enum(Condition, payload.get("condition"), Condition.UNKNOWN),
        channel=_enum(Channel, payload.get("channel"), Channel.RETAIL),
        seller=_text(payload.get("seller")),
        shipping_npr=_int(payload.get("shipping_npr")),
        in_stock=payload.get("in_stock") if isinstance(payload.get("in_stock"), bool) else None,
        warranty=_text(payload.get("warranty")),
        observed_at=_moment(payload.get("observed_at")),
    )


def listings_to_payload(listings: list[Listing]) -> dict[str, Any]:
    return {"listings": [listing_to_payload(listing) for listing in listings]}


def listings_from_payload(payload: dict[str, Any]) -> list[Listing]:
    raw = payload.get("listings")
    if not isinstance(raw, list):
        raise PayloadError("search payload has no listings")

    return [listing_from_payload(item) for item in raw if isinstance(item, dict)]


# --- Stage 6: the verdict --------------------------------------------------


def verdict_to_payload(verdict: Verdict) -> dict[str, Any]:
    return {
        "recommendation": verdict.recommendation,
        "spread_explanation": verdict.spread_explanation,
        "caveats": list(verdict.caveats),
        "cites": list(verdict.cites),
        "model_used": verdict.model_used,
        "dropped_citations": list(verdict.dropped_citations),
    }


def verdict_from_payload(payload: dict[str, Any]) -> Verdict:
    return Verdict(
        recommendation=str(payload.get("recommendation") or ""),
        spread_explanation=str(payload.get("spread_explanation") or ""),
        caveats=[str(note) for note in payload.get("caveats") or []],
        cites=[str(cited) for cited in payload.get("cites") or []],
        model_used=_text(payload.get("model_used")),
        dropped_citations=[str(cited) for cited in payload.get("dropped_citations") or []],
    )


def _enum[T](enum: type[T], value: Any, fallback: T) -> T:
    """Read an enum member, falling back rather than raising.

    A value this build does not recognise -- a channel added after the row was
    written -- should degrade the row, not discard the scan.
    """
    try:
        return enum(value)  # type: ignore[call-arg]
    except ValueError:
        return fallback


def _moment(value: Any) -> datetime:
    """Parse a stored timestamp, defaulting to now.

    An unreadable observation time makes a listing look newer than it is,
    which is the safe direction only because the alternative -- dropping the
    row -- loses a price the user could have seen. The freshness badge is
    driven by the scan's own timestamp regardless.
    """
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return datetime.now(UTC)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    return datetime.now(UTC)
