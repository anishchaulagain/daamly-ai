"""Seam: BooksMandalaAdapter.parse_listings().

What this catches: reading a store that publishes schema.org JSON-LD instead
of scrapeable HTML, and recovering the ISBN that makes a book listing exactly
identifiable.

This is the generality test for StoreAdapter. NeoStore is server-rendered
WooCommerce read with CSS selectors; BooksMandala is a Next.js app whose
product data arrives as structured JSON. If one protocol serves both, it is
not simply shaped around the first site that was implemented.

What this misses: whether BooksMandala's JSON-LD stays complete. It currently
omits condition, which matters for a shop that also sells used books.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from bhau.search.listing import Channel
from bhau.search.stores.booksmandala import BooksMandalaAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "booksmandala_books.html"


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture
def adapter() -> BooksMandalaAdapter:
    return BooksMandalaAdapter()


class TestParsing:
    def test_every_listed_book_becomes_a_listing(
        self, adapter: BooksMandalaAdapter, html: str
    ) -> None:
        """Drift alarm: if the JSON-LD shape changes, this drops to zero and
        fails rather than quietly returning an empty comparison."""
        assert len(adapter.parse_listings(html)) == 5

    def test_titles_come_through_intact(self, adapter: BooksMandalaAdapter, html: str) -> None:
        titles = [row.title for row in adapter.parse_listings(html)]

        assert "A Little Life" in titles
        # Apostrophes survive JSON decoding.
        assert "Man's Search For Meaning" in titles

    def test_listings_are_attributed_to_the_store(
        self, adapter: BooksMandalaAdapter, html: str
    ) -> None:
        for row in adapter.parse_listings(html):
            assert row.store == "booksmandala.com"
            assert row.channel is Channel.RETAIL
            assert row.url.startswith("https://booksmandala.com/books/")


class TestPricing:
    def test_prices_are_read_as_numbers_not_parsed_from_text(
        self, adapter: BooksMandalaAdapter, html: str
    ) -> None:
        """JSON-LD states the price numerically, so there is no currency mark,
        no grouping and no Devanagari to interpret -- and therefore nothing to
        misread."""
        rows = {row.title: row for row in adapter.parse_listings(html)}

        assert rows["A Little Life"].price_npr == 1118
        assert rows["White Nights"].price_npr == 318

    def test_only_npr_prices_are_accepted(self, adapter: BooksMandalaAdapter) -> None:
        """A price in another currency compared against rupees would be
        meaningless, and silently wrong rather than visibly missing."""
        page = _page(
            {
                "@type": "Book",
                "@id": "https://booksmandala.com/books/x-1",
                "name": "Imported Title",
                "offers": {"priceCurrency": "USD", "price": 20},
            }
        )

        rows = adapter.parse_listings(page)

        assert rows == [] or rows[0].price_npr is None

    def test_all_fixture_listings_are_comparable(
        self, adapter: BooksMandalaAdapter, html: str
    ) -> None:
        assert all(row.is_comparable for row in adapter.parse_listings(html))


class TestIdentifiers:
    def test_the_isbn_is_recovered_from_the_image_path(
        self, adapter: BooksMandalaAdapter, html: str
    ) -> None:
        """The strongest signal this site offers, and it is not in any obvious
        field -- the cover image lives under /media/books/<ISBN>/.

        An ISBN-13 is an EAN-13, so recovering it turns book matching from a
        fuzzy title comparison into an exact lookup. Titles are exactly where
        books are worst: editions, printings and translations share them.
        """
        rows = {row.title: row for row in adapter.parse_listings(html)}

        assert rows["A Little Life"].ean == "9781035035038"
        assert rows["East of Eden"].ean == "9780141185071"

    def test_a_listing_without_a_recoverable_isbn_still_parses(
        self, adapter: BooksMandalaAdapter
    ) -> None:
        """Missing the best signal is not a reason to drop the listing."""
        page = _page(
            {
                "@type": "Book",
                "@id": "https://booksmandala.com/books/y-2",
                "name": "No Cover",
                "offers": {"priceCurrency": "NPR", "price": 500},
            }
        )

        rows = adapter.parse_listings(page)

        assert len(rows) == 1
        assert rows[0].ean is None

    def test_a_non_isbn_number_in_the_path_is_not_taken_as_one(
        self, adapter: BooksMandalaAdapter
    ) -> None:
        """A wrong identifier is worse than none: it would short-circuit
        matching onto a different book entirely."""
        page = _page(
            {
                "@type": "Book",
                "@id": "https://booksmandala.com/books/z-3",
                "name": "Odd Path",
                "image": "https://books.bizmandala.com/media/books/12345/cover.webp",
                "offers": {"priceCurrency": "NPR", "price": 500},
            }
        )

        assert adapter.parse_listings(page)[0].ean is None


class TestAvailability:
    def test_schema_org_stock_status_is_read(self, adapter: BooksMandalaAdapter, html: str) -> None:
        assert all(row.in_stock for row in adapter.parse_listings(html))

    def test_out_of_stock_is_recognised(self, adapter: BooksMandalaAdapter) -> None:
        page = _page(
            {
                "@type": "Book",
                "@id": "https://booksmandala.com/books/gone-9",
                "name": "Sold Out",
                "offers": {
                    "priceCurrency": "NPR",
                    "price": 500,
                    "availability": "https://schema.org/OutOfStock",
                },
            }
        )

        assert adapter.parse_listings(page)[0].in_stock is False


class TestSiteSearch:
    def test_the_adapter_declares_that_it_cannot_search(self, adapter: BooksMandalaAdapter) -> None:
        """Same finding as NeoStore, and now looking like the norm rather than
        a quirk: '/books?q=palpasa', '/books?q=zzzznonsensequery' and '/books'
        all return the identical 48 titles. The filtering happens client-side.
        """
        assert adapter.supports_site_search is False

    def test_asking_for_a_search_url_fails_loudly(self, adapter: BooksMandalaAdapter) -> None:
        with pytest.raises(NotImplementedError):
            adapter.search_url("palpasa")


class TestDegradedInput:
    def test_a_page_without_json_ld_yields_nothing(self, adapter: BooksMandalaAdapter) -> None:
        assert adapter.parse_listings("<html><body>no data</body></html>") == []

    def test_malformed_json_ld_yields_nothing_rather_than_raising(
        self, adapter: BooksMandalaAdapter
    ) -> None:
        broken = '<script type="application/ld+json">{not json</script>'

        assert adapter.parse_listings(broken) == []

    def test_empty_input_yields_nothing(self, adapter: BooksMandalaAdapter) -> None:
        assert adapter.parse_listings("") == []


def _page(*books: dict[str, object]) -> str:
    """A minimal page carrying the JSON-LD shape BooksMandala publishes."""
    import json

    payload = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "mainEntity": {
            "@type": "ItemList",
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "item": book}
                for i, book in enumerate(books)
            ],
        },
    }
    return f'<script type="application/ld+json">{json.dumps(payload)}</script>'


class TestABookPage:
    """What metasearch mostly links to. The book is the document itself there,
    not an entry in a list."""

    def test_the_book_is_read(self, adapter: BooksMandalaAdapter) -> None:
        page = FIXTURE.with_name("booksmandala_book.html").read_text(encoding="utf-8")

        (listing,) = adapter.parse_listings(page)

        assert listing.title == "Atomic Habits"
        assert listing.price_npr == 1438
        assert listing.ean == "9781847941831"
        assert listing.in_stock is True
        assert listing.url == "https://booksmandala.com/books/atomic-habits-15626"

    def test_only_the_catalogue_is_worth_fetching(self, adapter: BooksMandalaAdapter) -> None:
        assert adapter.has_products("https://booksmandala.com/books/atomic-habits-15626")
        assert not adapter.has_products("https://booksmandala.com/author/james-clear")
