"""Seam: IttiAdapter.parse_listings().

What this catches: whether we read ITTI's Next.js flight payload correctly,
and whether we notice when its shape changes. The fixture is a real product
page from itti.com.np, trimmed to the flight chunks that carry the product
and its related products, so a renamed field fails a test here instead of
silently returning nothing in production.

What this misses: category pages, which render their products in the
browser and carry none in the payload, and anything ITTI changes in how the
chunks are split.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from bhau.search.listing import Channel
from bhau.search.stores.base import StoreAdapter
from bhau.search.stores.itti import IttiAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "itti_product.html"
PRODUCT_URL = "https://itti.com.np/product/asus-vivobook-15-k513ea-price-nepal"


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture
def adapter() -> IttiAdapter:
    return IttiAdapter()


class TestAProductPage:
    def test_only_the_product_the_url_names_is_listed(
        self, adapter: IttiAdapter, html: str
    ) -> None:
        """A product page carries a dozen related products too. Listing them
        would put a different laptop in the comparison every time this page
        was found for this one."""
        listings = adapter.parse_listings(html, PRODUCT_URL)

        assert [listing.url for listing in listings] == [PRODUCT_URL]

    def test_the_product_is_read_whole(self, adapter: IttiAdapter, html: str) -> None:
        (listing,) = adapter.parse_listings(html, PRODUCT_URL)

        assert listing.title.startswith("Asus VivoBook 15 K513EA i5 11th Gen")
        assert "512GB SSD" in listing.title
        assert listing.store == "itti.com.np"
        assert listing.channel == Channel.RETAIL

    def test_the_price_is_what_the_customer_pays(self, adapter: IttiAdapter, html: str) -> None:
        """The payload carries the struck-through mark price (105,000) next
        to the selling price. Quoting the mark price would put every
        discounted laptop above its real price."""
        (listing,) = adapter.parse_listings(html, PRODUCT_URL)

        assert listing.price_npr == 85_000

    def test_stock_is_read(self, adapter: IttiAdapter, html: str) -> None:
        (listing,) = adapter.parse_listings(html, PRODUCT_URL)
        assert listing.in_stock is False

    def test_a_product_page_whose_product_is_missing_lists_nothing(
        self, adapter: IttiAdapter, html: str
    ) -> None:
        """Better nothing than the related products standing in for it."""
        other = "https://itti.com.np/product/not-on-this-page"
        assert adapter.parse_listings(html, other) == []


class TestAnyOtherPage:
    def test_every_product_on_the_page_is_listed_once(
        self, adapter: IttiAdapter, html: str
    ) -> None:
        """Also the drift alarm: if the product objects change shape, this
        drops to zero and fails loudly."""
        listings = adapter.parse_listings(html, "https://itti.com.np/")

        assert len(listings) == 11
        assert len({listing.url for listing in listings}) == 11

    def test_links_point_at_the_product_page(self, adapter: IttiAdapter, html: str) -> None:
        for listing in adapter.parse_listings(html):
            assert listing.url.startswith("https://itti.com.np/product/")

    def test_every_listing_has_a_price(self, adapter: IttiAdapter, html: str) -> None:
        assert all(listing.price_npr for listing in adapter.parse_listings(html))

    def test_in_stock_and_out_of_stock_are_told_apart(
        self, adapter: IttiAdapter, html: str
    ) -> None:
        stock = {listing.in_stock for listing in adapter.parse_listings(html)}
        assert stock == {True, False}


class TestBadInput:
    @pytest.mark.parametrize("html", ["", "   ", "<html><body>nothing</body></html>"])
    def test_a_page_without_products_lists_nothing(self, adapter: IttiAdapter, html: str) -> None:
        assert adapter.parse_listings(html) == []

    def test_a_broken_chunk_does_not_cost_the_rest(self, adapter: IttiAdapter, html: str) -> None:
        broken = html.replace("self.__next_f.push([1,", 'self.__next_f.push([1,"\\x"]);x', 1)
        assert adapter.parse_listings(broken)


class TestHonesty:
    def test_only_product_pages_are_worth_fetching(self, adapter: IttiAdapter) -> None:
        """Category pages fill their shelves in the browser."""
        assert adapter.has_products(PRODUCT_URL)
        assert not adapter.has_products("https://itti.com.np/laptops-by-brands/asus-laptop-nepal")

    def test_it_is_a_store_adapter(self, adapter: IttiAdapter) -> None:
        assert isinstance(adapter, StoreAdapter)

    def test_it_does_not_claim_a_search_it_cannot_read(self, adapter: IttiAdapter) -> None:
        """ITTI's search renders in the browser; fetched as a page it holds
        no products at all."""
        assert adapter.supports_site_search is False
        with pytest.raises(NotImplementedError):
            adapter.search_url("vivobook")
