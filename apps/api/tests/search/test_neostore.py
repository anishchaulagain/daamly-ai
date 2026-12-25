"""Seam: NeoStoreAdapter.parse_listings().

What this catches: whether we read a real Nepali retailer's markup correctly,
and -- just as importantly -- whether we notice when that markup changes. The
fixture is a verbatim capture from neostore.com.np, so a selector that stops
matching fails a test here instead of silently returning zero listings in
production.

What this misses: anything the live site does that the capture did not, such
as out-of-stock rendering, which has not been observed yet.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from bhau.search.listing import Channel
from bhau.search.stores.neostore import NeoStoreAdapter
from selectolax.lexbor import LexborHTMLParser

FIXTURE = Path(__file__).parent / "fixtures" / "neostore_category.html"


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture
def adapter() -> NeoStoreAdapter:
    return NeoStoreAdapter()


class TestParsing:
    def test_every_product_card_becomes_a_listing(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        """Also the drift alarm: if the card selector stops matching, this
        drops to zero and fails loudly rather than returning an empty
        comparison that looks like 'no results'."""
        assert len(adapter.parse_listings(html)) == 3

    def test_the_full_title_is_taken_from_the_attribute(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        """The visible link text is truncated mid-word for layout ('Asus
        Vivobook Go 14 FHD | R5 40 | 8GB | '). The title attribute carries the
        whole thing, and matching needs the whole thing -- a truncated title
        loses the storage size and the model number.
        """
        titles = [row.title for row in adapter.parse_listings(html)]

        # The model number sits at the very end of the attribute and is absent
        # from the truncated visible text.
        assert any("E1404FA-EB1226W" in t for t in titles)

        # And the attribute is genuinely longer than what the page displays.
        first_link = LexborHTMLParser(html).css_first("h3.product-title a")
        assert first_link is not None
        visible = first_link.text(strip=True)
        attribute = titles[0]

        assert len(attribute) > len(visible)
        assert attribute.startswith(visible.rstrip())

    def test_listings_carry_absolute_urls(self, adapter: NeoStoreAdapter, html: str) -> None:
        for row in adapter.parse_listings(html):
            assert row.url.startswith("https://")

    def test_listings_are_attributed_to_the_store(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        for row in adapter.parse_listings(html):
            assert row.store == "neostore.com.np"
            assert row.channel is Channel.RETAIL


class TestPricing:
    def test_the_selling_price_is_used_not_the_struck_through_one(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        """The card shows two prices: price-first is what you pay, price-second
        is the crossed-out original.

        Reading them in document order, or taking the larger, would quote every
        discounted product above its real price -- and the whole point of the
        comparison is the real price.
        """
        rows = {row.title[:20]: row for row in adapter.parse_listings(html)}
        asus = next(row for key, row in rows.items() if key.startswith("Asus Vivobook"))

        assert asus.price_npr == 126_919

    def test_a_product_without_a_discount_still_gets_its_price(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        """One card in the capture has a price-second element that is present
        but empty. An empty element is not a missing one, and treating it as a
        parse failure would drop an undiscounted product entirely.
        """
        rows = [row for row in adapter.parse_listings(html) if "Lenovo" in row.title]

        assert rows
        assert rows[0].price_npr == 130_000

    def test_prices_without_a_space_after_the_currency_mark_parse(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        """The site renders 'Rs.126,919' with no separator at all."""
        assert all(row.price_npr for row in adapter.parse_listings(html))

    def test_all_listings_are_comparable(self, adapter: NeoStoreAdapter, html: str) -> None:
        assert all(row.is_comparable for row in adapter.parse_listings(html))


class TestAvailability:
    def test_an_add_to_cart_button_means_in_stock(
        self, adapter: NeoStoreAdapter, html: str
    ) -> None:
        assert all(row.in_stock for row in adapter.parse_listings(html))


class TestSiteSearch:
    def test_the_adapter_declares_that_it_cannot_search(self, adapter: NeoStoreAdapter) -> None:
        """NeoStore ignores its query parameter entirely.

        '/?s=vivobook', '/?s=zzzznonsense' and '/' all return the identical
        homepage. An adapter that pretended otherwise would flood every
        comparison with 42 unrelated products -- and fixture tests would never
        catch it, because that homepage parses perfectly.

        Discovery for this store goes through SearXNG with a site: filter,
        which is precisely why the search stage has two lanes.
        """
        assert adapter.supports_site_search is False

    def test_asking_for_a_search_url_fails_loudly(self, adapter: NeoStoreAdapter) -> None:
        with pytest.raises(NotImplementedError):
            adapter.search_url("vivobook")


class TestDegradedInput:
    def test_unrecognisable_html_yields_no_listings(self, adapter: NeoStoreAdapter) -> None:
        assert adapter.parse_listings("<html><body>nothing here</body></html>") == []

    def test_empty_input_yields_no_listings(self, adapter: NeoStoreAdapter) -> None:
        assert adapter.parse_listings("") == []

    def test_a_card_missing_its_link_is_skipped_not_fatal(self, adapter: NeoStoreAdapter) -> None:
        """One malformed card must not lose the rest of the page."""
        broken = (
            '<div class="product-item-box"><div class="product-description">'
            '<h3 class="product-title">no anchor</h3></div></div>'
            '<div class="product-item-box"><div class="product-description">'
            '<h3 class="product-title"><a title="Good One" href="/product/x">Good</a></h3>'
            '<div class="product-prices"><span class="price price-first">Rs.1,000</span></div>'
            "</div></div>"
        )

        rows = adapter.parse_listings(broken)

        assert len(rows) == 1
        assert rows[0].title == "Good One"


PRODUCT = Path(__file__).parent / "fixtures" / "neostore_product.html"
PRODUCT_URL = (
    "https://www.neostore.com.np/product/satechi-slim-x3-bluetooth-backlit-keyboard---sg-st-btsx3m"
)


class TestAProductPage:
    """What metasearch mostly links to. It is a different template from the
    category page, and reading only cards made every one of them empty."""

    def test_the_product_is_read(self, adapter: NeoStoreAdapter) -> None:
        (listing,) = adapter.parse_listings(PRODUCT.read_text(encoding="utf-8"), PRODUCT_URL)

        assert listing.title == "Satechi Slim X3 Bluetooth Backlit Keyboard - SG ST-BTSX3M"
        assert listing.price_npr == 13_900
        assert listing.url == PRODUCT_URL

    def test_search_engine_tracking_is_dropped_from_the_link(
        self, adapter: NeoStoreAdapter
    ) -> None:
        """Otherwise one product found twice is two listings."""
        html = PRODUCT.read_text(encoding="utf-8")
        (listing,) = adapter.parse_listings(html, f"{PRODUCT_URL}?srsltid=AY6E96")

        assert listing.url == PRODUCT_URL

    def test_a_withdrawn_product_is_not_a_listing(self, adapter: NeoStoreAdapter) -> None:
        """Captured live: a removed laptop still answers 200, with an empty
        heading and "Rs. 0"."""
        html = """<div class="summary"><h1 class="product_title entry-title"></h1>
            <p class="price"><span class="amount price-first">Rs. 0</span></p></div>"""

        assert adapter.parse_listings(html, PRODUCT_URL) == []


class TestWhichPagesAreWorthFetching:
    def test_the_blog_is_not(self, adapter: NeoStoreAdapter) -> None:
        assert not adapter.has_products("https://www.neostore.com.np/blog/best-laptop-deals")

    def test_products_and_categories_are(self, adapter: NeoStoreAdapter) -> None:
        assert adapter.has_products(PRODUCT_URL)
        assert adapter.has_products("https://www.neostore.com.np/product-category/laptops")
