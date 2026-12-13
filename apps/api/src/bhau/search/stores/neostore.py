"""NeoStore (neostore.com.np) -- Nepali electronics retailer.

Chosen as the first adapter after a live check found the plan's intended
first target, SmartDoko, returning HTTP 520 and Oliz returning 403. NeoStore
answers a plain GET at the simplest fetch tier, which makes it the right place
to prove the loop before touching anything behind Cloudflare.

Its robots.txt allows us (``User-agent: *`` / ``Allow: /``) and publishes
``Content-Signal: search=yes,ai-train=no,use=reference`` -- exactly the use
this project makes of it: indexing, short excerpts, and linking back.
"""

from __future__ import annotations

import logging
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from bhau.search.fetch import FetchTier
from bhau.search.listing import Channel, Listing, build_listing

logger = logging.getLogger(__name__)

_CARD = "div.product-item-box"
_TITLE_LINK = "h3.product-title a"

# The card renders two prices. price-first is what the customer pays;
# price-second is the struck-through original, shown only when discounted.
#
# Taking them in document order, or taking the larger, would quote every
# discounted product above its real price -- which is the one number the
# comparison exists to get right.
# span.price-second holds the original and is deliberately not read: the
# comparison needs what the customer actually pays.
_PRICE_PAID = "span.price-first"

_ADD_TO_CART = "button.add-to-cart"


class NeoStoreAdapter:
    """Reads NeoStore category and listing pages."""

    store = "neostore.com.np"
    base_url = "https://www.neostore.com.np"
    min_tier = FetchTier.SIMPLE

    supports_site_search = False
    """NeoStore ignores its query parameter.

    '/?s=vivobook', '/?s=zzzznonsense' and '/' all return the identical
    homepage. Declaring a search URL would flood every comparison with the
    same 42 unrelated products, and no fixture test would catch it because
    that homepage parses perfectly. Discovery goes through metasearch with a
    site: filter instead.
    """

    def search_url(self, query: str) -> str:
        raise NotImplementedError(
            f"{self.store} has no working URL search; use metasearch with site:{self.store}"
        )

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        """Extract every product card on a page.

        A card that cannot be read is skipped rather than raised on: one
        malformed entry must not cost the rest of the page.
        """
        if not html or not html.strip():
            return []

        tree = LexborHTMLParser(html)
        listings: list[Listing] = []

        for card in tree.css(_CARD):
            listing = self._parse_card(card, source_url)
            if listing is not None:
                listings.append(listing)

        return listings

    def _parse_card(self, card: LexborNode, source_url: str) -> Listing | None:
        link = card.css_first(_TITLE_LINK)
        if link is None:
            logger.debug("skipping product card with no title link")
            return None

        href = link.attributes.get("href")
        if not href:
            return None

        # The visible link text is truncated mid-word for layout; the title
        # attribute carries the whole name. Matching needs the whole name --
        # a truncated title loses the storage size and the model number.
        title = (link.attributes.get("title") or link.text(strip=True) or "").strip()
        if not title:
            return None

        return build_listing(
            url=urljoin(source_url or self.base_url, href),
            title=title,
            store=self.store,
            price_text=_text(card, _PRICE_PAID),
            channel=Channel.RETAIL,
            in_stock=card.css_first(_ADD_TO_CART) is not None,
        )


def _text(card: LexborNode, selector: str) -> str:
    """Text of a matched element, or empty when absent or blank.

    An element that is present but empty is a real case here: undiscounted
    products render price-second with nothing in it, and treating that as a
    parse failure would drop the product entirely.
    """
    node = card.css_first(selector)
    if node is None:
        return ""
    return node.text(strip=True) or ""
