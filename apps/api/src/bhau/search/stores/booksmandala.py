"""BooksMandala (booksmandala.com) -- Nepali bookshop.

Structurally the opposite of the NeoStore adapter, which is the point of
having it. NeoStore is server-rendered WooCommerce read with CSS selectors;
BooksMandala is a Next.js app that publishes schema.org JSON-LD. If one
StoreAdapter protocol serves both, it is not merely shaped around whichever
site happened to be implemented first.

Reading the published structured data is also simply better: prices arrive as
numbers, availability is explicit, and nothing breaks when the theme changes.
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

from bhau.search.fetch import FetchTier
from bhau.search.jsonld import iter_items, ld_blocks, offer_availability, offer_price
from bhau.search.listing import Channel, Listing, build_listing

logger = logging.getLogger(__name__)

# Cover images are served from /media/books/<ISBN>/..., which is the only
# place the identifier appears. An ISBN-13 is an EAN-13, so recovering it
# turns book matching from a fuzzy title comparison into an exact lookup --
# and titles are exactly where books are worst, since editions, printings and
# translations all share them.
#
# Thirteen digits are required. A shorter number in that position is some
# internal id, and a wrong identifier is worse than none: it would
# short-circuit matching onto a different book entirely.
_ISBN_IN_PATH = re.compile(r"/media/books/(97[89]\d{10})(?:[/-]|$)")


class BooksMandalaAdapter:
    """Reads BooksMandala shelves and book pages from their JSON-LD."""

    store = "booksmandala.com"
    base_url = "https://booksmandala.com"
    min_tier = FetchTier.SIMPLE

    supports_site_search = False
    """BooksMandala filters client-side.

    '/books?q=palpasa', '/books?q=zzzznonsensequery' and '/books' all return
    the identical 48 titles. The same finding as NeoStore, which makes it look
    like the norm for Nepali storefronts rather than a quirk of one.
    """

    def search_url(self, query: str) -> str:
        raise NotImplementedError(
            f"{self.store} filters client-side; use metasearch with site:{self.store}"
        )

    def has_products(self, url: str) -> bool:
        """The catalogue lives under /books, for shelves and single books."""
        return urlparse(url).path.startswith("/books")

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        listings: list[Listing] = []

        for document in ld_blocks(html):
            for item in iter_items(document):
                listing = self._parse_item(item)
                if listing is not None:
                    listings.append(listing)

        return listings

    def _parse_item(self, item: dict[str, Any]) -> Listing | None:
        url = item.get("@id") or item.get("url")
        name = item.get("name")

        if not isinstance(url, str) or not isinstance(name, str) or not name.strip():
            return None

        price = offer_price(item, currency="NPR")
        if price is None:
            # Either no price, or one quoted in another currency. Comparing a
            # dollar price against rupees would be meaningless.
            logger.debug("skipping %r: no NPR price", name)
            return None

        return build_listing(
            url=url,
            title=name.strip(),
            store=self.store,
            price_npr=price,
            ean=_isbn_from_image(item.get("image")),
            channel=Channel.RETAIL,
            in_stock=offer_availability(item),
        )


def _isbn_from_image(image: Any) -> str | None:
    """Recover an ISBN-13 from a cover image URL."""
    if isinstance(image, list):
        image = next((i for i in image if isinstance(i, str)), None)
    if not isinstance(image, str):
        return None

    match = _ISBN_IN_PATH.search(image)
    return match.group(1) if match else None
