"""Seam: build_query_strings().

What this catches: what we actually type into a search engine. The best
identification in the world is wasted if the query omits the variant, or
forgets that the user is shopping in Nepal and returns Indian retail prices.

What this misses: whether any Nepali site has the product. That is the search
stage's problem.
"""

from __future__ import annotations

import pytest
from bhau.extract.query import Identifiers, ProductQuery, Variant
from bhau.extract.search_terms import NEPAL_SITES, build_query_strings, sites_for


def query(**overrides: object) -> ProductQuery:
    base: dict[str, object] = {
        "brand": "Dell",
        "model": "Vostro 15 3520",
        "category": "laptop",
    }
    base.update(overrides)
    return ProductQuery(**base)  # type: ignore[arg-type]


class TestRanking:
    def test_an_identifier_query_comes_first(self) -> None:
        """An EAN is an exact lookup. Nothing a title search can produce beats
        it, so it should be tried before anything else."""
        strings = build_query_strings(query(identifiers=Identifiers(ean="5901234123457")))

        assert "5901234123457" in strings[0]

    def test_an_identifier_alone_is_searchable(self) -> None:
        """Regression: a barcode-only query produced no search strings at all.

        The guard that rejects an empty query sat above the identifier
        queries, so a scan that read an EAN off the packaging -- and knew the
        product exactly -- was discarded as unsearchable, while a vague
        brand-and-category guess was not.
        """
        strings = build_query_strings(ProductQuery(identifiers=Identifiers(ean="5901234123457")))

        assert strings
        assert any("5901234123457" in s for s in strings)

    def test_the_variant_appears_before_the_bare_model(self) -> None:
        """A bare-model search returns every configuration at every price. The
        specific one has to be tried first or the comparison fills up with
        cheaper variants of a different machine.
        """
        strings = build_query_strings(query(variant=Variant(storage="512GB")))

        with_variant = next(i for i, s in enumerate(strings) if "512GB" in s)
        bare = next(i for i, s in enumerate(strings) if "512GB" not in s)

        assert with_variant < bare


class TestNepalTargeting:
    def test_queries_name_nepal(self) -> None:
        """Without it, search engines return Indian and global retail prices,
        which are not available to the user and not comparable."""
        strings = build_query_strings(query())

        assert any("Nepal" in s for s in strings)

    def test_site_restricted_queries_are_generated_for_nepali_retailers(self) -> None:
        strings = build_query_strings(query())

        assert any("site:daraz.com.np" in s for s in strings)
        assert any("site:hamrobazaar.com" in s for s in strings)

    def test_every_configured_site_gets_a_query(self) -> None:
        strings = build_query_strings(query())

        for site in NEPAL_SITES:
            assert any(f"site:{site}" in s for s in strings), site

    def test_no_site_queries_without_something_to_search_for(self) -> None:
        """'site:daraz.com.np' on its own returns the entire catalogue."""
        strings = build_query_strings(ProductQuery(keywords=[]))

        assert strings == []


class TestPhrasing:
    def test_the_model_is_quoted_for_an_exact_match(self) -> None:
        """Unquoted, 'Vostro 15 3520' matches pages containing those words
        anywhere, which on a marketplace is most of them."""
        strings = build_query_strings(query())

        assert any('"Vostro 15 3520"' in s for s in strings)

    def test_the_brand_is_not_repeated_when_the_model_already_carries_it(self) -> None:
        strings = build_query_strings(query(brand="Dell", model="Dell Vostro 3520"))

        assert not any(s.lower().count("dell") > 1 for s in strings)

    def test_queries_are_deduplicated(self) -> None:
        strings = build_query_strings(query())

        assert len(strings) == len(set(strings))


class TestDegradedInput:
    def test_a_model_alone_is_still_searchable(self) -> None:
        strings = build_query_strings(ProductQuery(model="X1502ZA"))

        assert strings
        assert any("X1502ZA" in s for s in strings)

    def test_keywords_alone_are_still_searchable(self) -> None:
        """A product nobody could name is still worth searching for by
        description."""
        strings = build_query_strings(
            ProductQuery(category="rice cooker", keywords=["Yasuda", "1.8 litre"])
        )

        assert strings
        assert any("Yasuda" in s for s in strings)

    def test_an_empty_query_produces_nothing(self) -> None:
        """Searching on nothing returns noise and spends a real request."""
        assert build_query_strings(ProductQuery()) == []


class TestStoreOrder:
    """A scan fires only the first few queries, so order decides which stores
    are searched at all."""

    def test_the_stores_we_can_read_come_first(self) -> None:
        assert sites_for("laptop")[:2] == ("itti.com.np", "neostore.com.np")

    @pytest.mark.parametrize("category", ["book", "Books", "novel", "paperback book"])
    def test_a_book_goes_to_the_bookshop_first(self, category: str) -> None:
        assert sites_for(category)[0] == "booksmandala.com"

    @pytest.mark.parametrize("category", ["notebook", "MacBook laptop", None, ""])
    def test_a_notebook_is_not_a_book(self, category: str | None) -> None:
        assert sites_for(category)[0] == "itti.com.np"

    def test_stores_that_refuse_our_crawler_are_not_searched(self) -> None:
        for category in ("laptop", "book"):
            assert not {"smartdoko.com", "olizstore.com"} & set(sites_for(category))

    def test_rephrasings_wait_until_every_store_has_been_asked(self) -> None:
        strings = build_query_strings(query(variant=Variant(storage="512GB")))
        last_store = max(i for i, s in enumerate(strings) if "site:" in s)

        assert strings.index('Dell "Vostro 15 3520" laptop Nepal') > last_store
