"""ITTI (itti.com.np) -- Nepali laptop and electronics retailer.

Chosen after a live check of the plan's Phase 9 stores (2026-12-24):
SmartDoko answered 520 from Cloudflare, Oliz's domain no longer resolves,
Jeevee and Muncha disallow their search pages in robots.txt, and Hamrobazaar
renders its results in the browser. ITTI's robots.txt allows everything but
``/api/``, and it answers a plain GET.

ITTI is a Next.js App Router site, so its pages carry no product cards in
the HTML. The products are in the page's flight payload as JSON objects --
name, slug, and a price block with the selling price and stock -- which is
what this reads (see ``bhau.search.flight``).
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

from bhau.search.fetch import FetchTier
from bhau.search.flight import find_objects, flight_payload
from bhau.search.listing import Channel, Listing, build_listing

logger = logging.getLogger(__name__)

_PRODUCT_PATH = "/product/"


def _is_product(found: dict[str, Any]) -> bool:
    price = found.get("price")
    return (
        isinstance(found.get("name"), str)
        and isinstance(found.get("slug"), str)
        and isinstance(price, dict)
        and "selling_price" in price
    )


class IttiAdapter:
    """Reads ITTI product pages, and any page that lists products."""

    store = "itti.com.np"
    base_url = "https://itti.com.np"
    min_tier = FetchTier.SIMPLE

    supports_site_search = False
    """ITTI's search page renders its results in the browser, from an API
    that robots.txt disallows. Fetched as a page, '/search?q=vivobook' holds
    no products at all, so discovery goes through metasearch with a site:
    filter, which mostly lands on product pages."""

    def search_url(self, query: str) -> str:
        raise NotImplementedError(
            f"{self.store} has no readable URL search; use metasearch with site:{self.store}"
        )

    def has_products(self, url: str) -> bool:
        """Only product pages. Category pages fill their shelves in the
        browser and carry none in the payload."""
        return _product_slug(url) is not None

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        """Every product the page carries -- or, on a product page, just that
        product.

        A product page also carries a dozen related products. Listing them
        would put a different laptop in the comparison every time the page
        was found for this one, so on a product page only the product its
        URL names is kept.
        """
        if not html or not html.strip():
            return []

        products = find_objects(flight_payload(html), '{"id":', _is_product)

        page_slug = _product_slug(source_url)
        seen: set[str] = set()
        listings: list[Listing] = []

        for product in products:
            slug = product["slug"]
            if slug in seen or (page_slug is not None and slug != page_slug):
                continue
            seen.add(slug)

            listing = self._listing(product)
            if listing is not None:
                listings.append(listing)

        return listings

    def _listing(self, product: dict[str, Any]) -> Listing | None:
        title = product["name"].strip()
        if not title:
            return None

        price = product["price"]
        # selling_price is what the customer pays. mark_price is the
        # struck-through original, and quoting it would put every discounted
        # laptop above its real price.
        selling = price.get("selling_price")
        in_stock = price.get("in_stock")

        return build_listing(
            url=f"{self.base_url}{_PRODUCT_PATH}{product['slug']}",
            title=title,
            store=self.store,
            price_npr=int(selling) if isinstance(selling, int | float) and selling > 0 else None,
            channel=Channel.RETAIL,
            in_stock=in_stock if isinstance(in_stock, bool) else None,
        )


def _product_slug(url: str) -> str | None:
    """The slug a product page's URL names, or None for any other page."""
    path = urlparse(url).path
    if not path.startswith(_PRODUCT_PATH):
        return None
    slug = path[len(_PRODUCT_PATH) :].strip("/")
    return slug or None
