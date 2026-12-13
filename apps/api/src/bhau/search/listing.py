"""The normalized listing.

One row of the comparison, whatever site it came from. Three judgements are
made here, and all three are about refusing to overstate what a page said:

- what the price is, parsed by the same rules used on quotations
- whether there is a price at all
- what condition the item is in

Conflating a used phone with a new one, or inventing a number for a listing
that never stated one, produces a comparison that is confidently wrong -- and
the user is about to spend money on it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from bhau.ocr.tokens import parse_price_npr


class Channel(StrEnum):
    """Where a listing came from.

    Drives how much the UI is willing to claim about it: retail rows anchor
    "what should it cost", social rows answer "where can I get this".
    """

    RETAIL = "retail"
    SOCIAL = "social"
    MERCHANT = "merchant"


class Condition(StrEnum):
    NEW = "new"
    USED = "used"
    REFURBISHED = "refurbished"
    UNKNOWN = "unknown"


# Phrases used instead of a price.
#
# Nepali social sellers routinely write "price inbox" rather than a number,
# and "negotiable" on its own states no figure either. Inferring one would put
# a fabricated price into a comparison someone is about to act on.
_UNDISCLOSED = re.compile(
    r"\b(inbox|in\s?box|pm\s+for|dm\s+for|message\s+for|call\s+for|contact\s+for"
    r"|ask\s+for|negotiable|nego|price\s+on\s+request)\b"
    r"|इनबक्स|सम्पर्क",
    re.IGNORECASE,
)

_REFURBISHED = re.compile(r"\b(refurbish(ed)?|refurb|renewed)\b", re.IGNORECASE)
_USED = re.compile(
    r"\b(used|second\s?hand|2nd\s?hand|pre[\s-]?owned|preloved)\b|सेकेन्ड",
    re.IGNORECASE,
)
_NEW = re.compile(r"\b(brand\s?new|sealed|unopened|brand-new)\b|नयाँ", re.IGNORECASE)


def detect_condition(text: str) -> Condition:
    """Read condition from a listing title.

    Refurbished is checked before used: "refurbished" implies prior ownership,
    but the two command different prices and should not be merged.
    """
    if _REFURBISHED.search(text):
        return Condition.REFURBISHED
    if _USED.search(text):
        return Condition.USED
    if _NEW.search(text):
        return Condition.NEW
    return Condition.UNKNOWN


def is_price_disclosed(text: str) -> bool:
    """Whether a fragment actually states a price."""
    if not text or not text.strip():
        return False
    if _UNDISCLOSED.search(text):
        return False
    return parse_price_npr(text) is not None


@dataclass(frozen=True, slots=True)
class Listing:
    """One offer, from one source, observed at one moment."""

    url: str
    title: str
    store: str
    price_npr: int | None = None
    """Whole rupees. ``None`` means the listing stated no price."""

    ean: str | None = None
    """Exact product identifier, when the store publishes one.

    The strongest matching signal available: it turns a fuzzy title comparison
    into a lookup. Books make the case plainly -- editions, printings and
    translations share a title, but each carries its own ISBN-13, which is an
    EAN-13.
    """

    condition: Condition = Condition.UNKNOWN
    channel: Channel = Channel.RETAIL
    seller: str | None = None
    shipping_npr: int | None = None
    """``None`` means unknown, which is not the same as free."""

    in_stock: bool | None = None
    warranty: str | None = None
    observed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    """A price is only true at a moment. Without this, a stale row is
    indistinguishable from a fresh one."""

    @property
    def price_disclosed(self) -> bool:
        return self.price_npr is not None

    @property
    def is_comparable(self) -> bool:
        """Whether this row may contribute to price statistics.

        A listing without a price still answers "where can I get this", but it
        cannot answer "what should it cost".
        """
        return self.price_npr is not None

    @property
    def shipping_known(self) -> bool:
        return self.shipping_npr is not None

    @property
    def landed_cost_npr(self) -> int | None:
        """What the user actually pays.

        The cheapest listing is not the cheapest purchase -- outside-valley
        delivery can reorder the ranking.

        Unknown shipping is *not* treated as free. Doing so would make a
        listing look cheaper than it may be, and the ranking would quietly
        favour whichever store is least forthcoming about delivery.
        """
        if self.price_npr is None:
            return None
        return self.price_npr + (self.shipping_npr or 0)


def build_listing(
    url: str,
    title: str,
    store: str,
    *,
    price_text: str = "",
    price_npr: int | None = None,
    ean: str | None = None,
    condition: Condition | None = None,
    channel: Channel = Channel.RETAIL,
    seller: str | None = None,
    shipping_npr: int | None = None,
    in_stock: bool | None = None,
    warranty: str | None = None,
) -> Listing:
    """Normalize whatever a page said into one comparable row.

    ``condition`` overrides what the title implies: a store that states it in a
    dedicated field is more reliable than a word in a product name.
    """
    # A numeric price given directly wins over text parsing. Stores that
    # publish structured data state the amount as a number, where there is no
    # currency mark, grouping or script to interpret -- and so nothing to
    # misread.
    if price_npr is None:
        price_npr = parse_price_npr(price_text) if is_price_disclosed(price_text) else None

    return Listing(
        url=url,
        title=title,
        store=store,
        price_npr=price_npr,
        ean=ean,
        condition=condition if condition is not None else detect_condition(title),
        channel=channel,
        seller=seller,
        shipping_npr=shipping_npr,
        in_stock=in_stock,
        warranty=warranty,
    )
