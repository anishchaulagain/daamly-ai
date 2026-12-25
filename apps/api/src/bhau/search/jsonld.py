"""Reading schema.org JSON-LD out of a page.

Where a site publishes structured data, prefer it to CSS selectors. It is a
contract the site chose to publish for machines, so it states prices
numerically, names availability explicitly, and survives the theme changes and
class renames that break selectors.

Shared across adapters because it is not specific to any one store -- several
Nepali retailers run stacks that emit it by default.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from typing import Any

logger = logging.getLogger(__name__)

_LD_BLOCK = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)

IN_STOCK = "instock"
OUT_OF_STOCK = "outofstock"


def ld_blocks(html: str) -> Iterator[Any]:
    """Yield every parseable JSON-LD document in a page.

    A block that will not parse is skipped rather than raised on. Pages
    routinely carry several, and one malformed block must not cost the others.
    """
    if not html:
        return

    for raw in _LD_BLOCK.findall(html):
        try:
            yield json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug("skipping unparseable JSON-LD block: %s", exc)


def iter_items(document: Any) -> Iterator[dict[str, Any]]:
    """Yield the product-like entries inside a JSON-LD document.

    Handles the shapes sites actually use: a bare list, an ``ItemList``, a
    page wrapping one in ``mainEntity``, or -- on a product's own page -- the
    product itself, recognised by its ``offers``.
    """
    if isinstance(document, list):
        for entry in document:
            yield from iter_items(entry)
        return

    if not isinstance(document, dict):
        return

    if "offers" in document:
        yield document
        return

    main = document.get("mainEntity")
    if isinstance(main, dict | list):
        yield from iter_items(main)

    elements = document.get("itemListElement")
    if isinstance(elements, list):
        for element in elements:
            if not isinstance(element, dict):
                continue
            item = element.get("item")
            if isinstance(item, dict):
                yield item
            elif element.get("@type") not in {"ListItem", None}:
                yield element


def offer_price(item: dict[str, Any], currency: str = "NPR") -> int | None:
    """Price from an item's offer, only when quoted in the wanted currency.

    A price in another currency compared against rupees would be meaningless,
    and silently wrong rather than visibly missing -- so it is refused rather
    than converted.
    """
    offers = item.get("offers")
    if isinstance(offers, list):
        offers = next((o for o in offers if isinstance(o, dict)), None)
    if not isinstance(offers, dict):
        return None

    if str(offers.get("priceCurrency", currency)).upper() != currency.upper():
        return None

    try:
        price = float(offers["price"])
    except (KeyError, TypeError, ValueError):
        return None

    return int(price) if price > 0 else None


def offer_availability(item: dict[str, Any]) -> bool | None:
    """Stock status from an item's offer.

    ``None`` when unstated, which is not the same as out of stock.
    """
    offers = item.get("offers")
    if isinstance(offers, list):
        offers = next((o for o in offers if isinstance(o, dict)), None)
    if not isinstance(offers, dict):
        return None

    availability = str(offers.get("availability", "")).lower()
    if IN_STOCK in availability:
        return True
    if OUT_OF_STOCK in availability:
        return False
    return None
