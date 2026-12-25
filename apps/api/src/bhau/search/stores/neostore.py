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
from urllib.parse import urljoin, urlparse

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

# A product's own page is a different template with the same price classes.
_PRODUCT_PATH = "/product/"
_PAGE_TITLE = "h1.product_title"
_PAGE_SUMMARY = "div.summary"


class NeoStoreAdapter:
    """Reads NeoStore category pages and product pages."""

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

    def has_products(self, url: str) -> bool:
        """Everything but the blog, whose "price in Nepal" articles outrank
        the shop for exactly the queries a scan makes."""
        return not urlparse(url).path.startswith("/blog")

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        """Extract the product a product page is about, or every card on any
        other page.

        A card that cannot be read is skipped rather than raised on: one
        malformed entry must not cost the rest of the page.
        """
        if not html or not html.strip():
            return []

        tree = LexborHTMLParser(html)

        if urlparse(source_url).path.startswith(_PRODUCT_PATH):
            product = self._parse_product_page(tree, source_url)
            return [product] if product is not None else []

        listings: list[Listing] = []

        for card in tree.css(_CARD):
            listing = self._parse_card(card, source_url)
            if listing is not None:
                listings.append(listing)

        return listings

    def _parse_product_page(self, tree: LexborHTMLParser, source_url: str) -> Listing | None:
        """The one product a /product/ page describes.

        A withdrawn product still answers 200, with an empty heading and a
        price of "Rs. 0". It is no longer for sale, so it is no listing.
        """
        heading = tree.css_first(_PAGE_TITLE)
        summary = tree.css_first(_PAGE_SUMMARY)
        title = heading.text(strip=True) if heading is not None else ""
        if not title or summary is None:
            return None

        return build_listing(
            # Search engines append their own tracking to the link.
            url=urljoin(source_url, urlparse(source_url).path),
            title=title,
            store=self.store,
            price_text=_text(summary, _PRICE_PAID),
            channel=Channel.RETAIL,
            # The page shows the same "Buy Now" either way, so it does not say.
            in_stock=None,
        )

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
