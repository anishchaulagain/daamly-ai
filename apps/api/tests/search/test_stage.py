"""Seam: SearchStage.run().

What this catches: the wiring that makes Stages 3 and 4 one thing. A
ProductQuery goes in, listings come out, and along the way the stage decides
what to search, which adapter owns a result, and what to do when a store
fails.

The decisions that matter here are mostly about restraint: not searching on a
guess, not fetching the same page twice, and not letting one broken store cost
the comparison.

What this misses: whether the listings found are the *same product*. That is
the matching stage, which does not exist yet.
"""

from __future__ import annotations

from typing import Any

import pytest
from bhau.extract.query import Identifiers, ProductQuery
from bhau.search.fetch import BlockedByRobotsError, FetchResult, FetchTier
from bhau.search.listing import Listing
from bhau.search.searxng import SearchResult
from bhau.search.stage import SearchStage

QUERY = ProductQuery(brand="Dell", model="Vostro 15 3520", category="laptop")


class FakeMetasearch:
    def __init__(self, results: list[SearchResult] | None = None) -> None:
        self.results = results or []
        self.queries: list[str] = []

    def search(self, query: str, *, limit: int = 20) -> list[SearchResult]:
        self.queries.append(query)
        return self.results


class FakeFetcher:
    def __init__(self, pages: dict[str, str] | None = None) -> None:
        self.pages = pages or {}
        self.fetched: list[str] = []
        self.blocked: set[str] = set()
        self.errors: dict[str, Exception] = {}

    def get(self, url: str, min_tier: FetchTier = FetchTier.SIMPLE) -> FetchResult:
        self.fetched.append(url)
        if url in self.blocked:
            raise BlockedByRobotsError(f"robots.txt disallows {url}")
        if url in self.errors:
            raise self.errors[url]
        return FetchResult(url=url, status=200, html=self.pages.get(url, ""), tier_used=min_tier)


class FakeAdapter:
    """A store adapter that returns whatever the test configures."""

    min_tier = FetchTier.SIMPLE
    supports_site_search = False

    def __init__(self, store: str, listings: list[Listing] | None = None) -> None:
        self.store = store
        self.base_url = f"https://{store}"
        self._listings = listings or []
        self.parsed: list[str] = []
        self.barren: set[str] = set()
        """URLs this store says carry no products."""

    def has_products(self, url: str) -> bool:
        return url not in self.barren

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        self.parsed.append(source_url)
        return list(self._listings)

    def search_url(self, query: str) -> str:
        raise NotImplementedError


def listing(url: str, store: str, title: str = "Dell Vostro 15 3520") -> Listing:
    return Listing(url=url, title=title, store=store, price_npr=55_999)


def result(url: str, title: str = "Dell Vostro 3520", content: str = "Rs. 55,999") -> SearchResult:
    return SearchResult(url=url, title=title, snippet=content, engine="google")


def stage(**kwargs: Any) -> SearchStage:
    kwargs.setdefault("metasearch", FakeMetasearch())
    kwargs.setdefault("fetcher", FakeFetcher())
    kwargs.setdefault("adapters", [])
    return SearchStage(**kwargs)


class TestRestraint:
    def test_an_unconfirmed_query_is_not_searched(self) -> None:
        """Searching on a guess spends real requests and returns prices for
        whatever the guess happened to be. The user confirms first."""
        meta = FakeMetasearch([result("https://neostore.com.np/product/1")])
        unconfirmed = ProductQuery(brand=None, model=None, uncertain_fields=["brand"])

        outcome = stage(metasearch=meta).run(unconfirmed)

        assert outcome.skipped
        assert outcome.listings == []
        assert meta.queries == []

    def test_a_barcode_query_is_searched_without_confirmation(self) -> None:
        """An identifier is not a guess, so there is nothing to confirm."""
        meta = FakeMetasearch()
        exact = ProductQuery(identifiers=Identifiers(ean="5901234123457"))

        outcome = stage(metasearch=meta).run(exact)

        assert not outcome.skipped
        assert meta.queries

    def test_an_empty_query_is_not_searched(self) -> None:
        outcome = stage().run(ProductQuery())

        assert outcome.skipped


class TestMetasearch:
    def test_query_strings_are_built_from_the_product(self) -> None:
        meta = FakeMetasearch()

        stage(metasearch=meta).run(QUERY)

        assert meta.queries
        assert any("Nepal" in q for q in meta.queries)
        assert any('"Vostro 15 3520"' in q for q in meta.queries)

    def test_the_number_of_queries_is_capped(self) -> None:
        """Stage 3 generates a dozen or more phrasings, including one per
        store. Firing all of them at every scan is a lot of traffic for
        diminishing returns."""
        meta = FakeMetasearch()

        stage(metasearch=meta, max_queries=3).run(QUERY)

        assert len(meta.queries) == 3


class TestRouting:
    def test_a_result_is_parsed_by_the_adapter_that_owns_its_host(self) -> None:
        adapter = FakeAdapter(
            "neostore.com.np", [listing("https://neostore.com.np/product/1", "neostore.com.np")]
        )
        meta = FakeMetasearch([result("https://www.neostore.com.np/product/1")])
        fetcher = FakeFetcher({"https://www.neostore.com.np/product/1": "<html>page</html>"})

        outcome = stage(metasearch=meta, fetcher=fetcher, adapters=[adapter]).run(QUERY)

        assert adapter.parsed == ["https://www.neostore.com.np/product/1"]
        assert len(outcome.listings) == 1

    def test_host_matching_ignores_the_www_prefix(self) -> None:
        """Search engines return both forms for the same site."""
        adapter = FakeAdapter(
            "neostore.com.np", [listing("https://neostore.com.np/p/1", "neostore.com.np")]
        )
        meta = FakeMetasearch([result("https://www.neostore.com.np/p/1")])

        outcome = stage(metasearch=meta, adapters=[adapter]).run(QUERY)

        assert outcome.listings

    def test_a_result_from_an_unknown_host_still_becomes_a_listing(self) -> None:
        """The reason metasearch is a lane rather than a fallback.

        A store nobody wrote an adapter for still has a title and a snippet,
        and the snippet usually carries the price. Discarding it would throw
        away the only coverage of the long tail.
        """
        meta = FakeMetasearch(
            [result("https://hukut.com/product/9", "Dell Vostro 3520", "Rs. 54,500")]
        )

        outcome = stage(metasearch=meta).run(QUERY)

        assert len(outcome.listings) == 1
        assert outcome.listings[0].store == "hukut.com"
        assert outcome.listings[0].price_npr == 54_500

    def test_an_unknown_host_without_a_price_is_still_recorded(self) -> None:
        """It answers 'where can I get this' even when it cannot answer 'what
        should it cost'."""
        meta = FakeMetasearch(
            [result("https://hukut.com/p/1", "Dell Vostro Nepal", "no price here")]
        )

        outcome = stage(metasearch=meta).run(QUERY)

        assert len(outcome.listings) == 1
        assert not outcome.listings[0].is_comparable


class TestDeduplication:
    def test_the_same_url_is_fetched_only_once(self) -> None:
        """Several query phrasings return the same product page. Fetching it
        per phrasing would multiply our traffic against one store for nothing.
        """
        adapter = FakeAdapter(
            "neostore.com.np", [listing("https://neostore.com.np/p/1", "neostore.com.np")]
        )
        meta = FakeMetasearch([result("https://neostore.com.np/p/1")])
        fetcher = FakeFetcher({"https://neostore.com.np/p/1": "<html>x</html>"})

        stage(metasearch=meta, fetcher=fetcher, adapters=[adapter], max_queries=4).run(QUERY)

        assert fetcher.fetched.count("https://neostore.com.np/p/1") == 1

    def test_duplicate_listings_are_collapsed(self) -> None:
        duplicate = listing("https://neostore.com.np/p/1", "neostore.com.np")
        adapter = FakeAdapter("neostore.com.np", [duplicate, duplicate])
        meta = FakeMetasearch([result("https://neostore.com.np/p/1")])

        outcome = stage(metasearch=meta, adapters=[adapter]).run(QUERY)

        assert len(outcome.listings) == 1


class TestFailureIsolation:
    def test_a_store_blocked_by_robots_is_recorded_not_raised(self) -> None:
        adapter = FakeAdapter("neostore.com.np")
        meta = FakeMetasearch([result("https://neostore.com.np/p/1")])
        fetcher = FakeFetcher()
        fetcher.blocked.add("https://neostore.com.np/p/1")

        outcome = stage(metasearch=meta, fetcher=fetcher, adapters=[adapter]).run(QUERY)

        assert outcome.listings == []
        assert "neostore.com.np" in outcome.failures

    def test_one_broken_store_does_not_cost_the_others(self) -> None:
        """The whole point of isolating failures. A comparison across nine
        stores should lose one, not all nine."""
        good = FakeAdapter(
            "neostore.com.np", [listing("https://neostore.com.np/p/1", "neostore.com.np")]
        )
        bad = FakeAdapter("booksmandala.com")
        meta = FakeMetasearch(
            [result("https://neostore.com.np/p/1"), result("https://booksmandala.com/b/1")]
        )
        fetcher = FakeFetcher({"https://neostore.com.np/p/1": "<html>x</html>"})
        fetcher.errors["https://booksmandala.com/b/1"] = OSError("connection reset")

        outcome = stage(metasearch=meta, fetcher=fetcher, adapters=[good, bad]).run(QUERY)

        assert len(outcome.listings) == 1
        assert "booksmandala.com" in outcome.failures

    def test_stores_that_answered_are_reported(self) -> None:
        """The UI needs to say what was actually covered. 'No results from 9
        stores' and 'no results from 2 stores, 7 failed' are different
        answers."""
        adapter = FakeAdapter(
            "neostore.com.np", [listing("https://neostore.com.np/p/1", "neostore.com.np")]
        )
        meta = FakeMetasearch([result("https://neostore.com.np/p/1")])

        outcome = stage(metasearch=meta, adapters=[adapter]).run(QUERY)

        assert "neostore.com.np" in outcome.searched_stores


class TestBudget:
    def test_the_number_of_page_fetches_is_capped(self) -> None:
        """Without a cap, one scan could fetch every result of every query
        phrasing -- hundreds of requests against stores we are trying to be
        light on."""
        adapter = FakeAdapter("neostore.com.np")
        meta = FakeMetasearch([result(f"https://neostore.com.np/p/{i}") for i in range(30)])
        fetcher = FakeFetcher()

        stage(metasearch=meta, fetcher=fetcher, adapters=[adapter], max_fetches=5).run(QUERY)

        assert len(fetcher.fetched) == 5

    def test_a_truncated_search_says_so(self) -> None:
        adapter = FakeAdapter("neostore.com.np")
        meta = FakeMetasearch([result(f"https://neostore.com.np/p/{i}") for i in range(30)])

        outcome = stage(metasearch=meta, adapters=[adapter], max_fetches=5).run(QUERY)

        assert outcome.truncated


@pytest.mark.parametrize("tier", [FetchTier.SIMPLE, FetchTier.IMPERSONATE])
def test_each_store_is_fetched_at_the_tier_it_declares(tier: FetchTier) -> None:
    """A protected store should not waste a doomed plain request, and a simple
    one should never pay for a browser."""
    adapter = FakeAdapter("olizstore.com")
    adapter.min_tier = tier

    class RecordingFetcher(FakeFetcher):
        def __init__(self) -> None:
            super().__init__()
            self.tiers: list[FetchTier] = []

        def get(self, url: str, min_tier: FetchTier = FetchTier.SIMPLE) -> FetchResult:
            self.tiers.append(min_tier)
            return super().get(url, min_tier)

    fetcher = RecordingFetcher()
    meta = FakeMetasearch([result("https://olizstore.com/p/1")])

    stage(metasearch=meta, fetcher=fetcher, adapters=[adapter]).run(QUERY)

    assert fetcher.tiers == [tier]


QUERY = ProductQuery(brand="Dell", model="Vostro 15 3520", confidence={"brand": 0.9, "model": 0.9})


class TestWhatCountsAsASeller:
    """Seen live: for a laptop query, a YouTube unboxing and a Facebook post
    were the only two "matches", and both sat in the retail price table."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/watch?v=abc",
            "https://en.wikipedia.org/wiki/Dell",
            "https://finance.yahoo.com/quote/DELL",
            "https://www.reddit.com/r/laptops/1",
            # A news site's indicative price set the headline on a live run,
            # Rs 19,000 under the cheapest real shop.
            "https://gadgets.thenepalicomment.com/dell-vostro-15-3520",
            "https://www.gadgetbytenepal.com/dell-vostro-3520-price",
        ],
    )
    def test_a_site_that_sells_nothing_is_dropped(self, url: str) -> None:
        meta = FakeMetasearch([result(url), result("https://neostore.com.np/product/1")])

        outcome = stage(metasearch=meta).run(QUERY)

        assert [found.url for found in outcome.listings] == ["https://neostore.com.np/product/1"]

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.facebook.com/shop/posts/1",
            "https://m.facebook.com/shop/posts/1",
            "https://www.instagram.com/p/abc",
            "https://www.tiktok.com/@shop/video/1",
        ],
    )
    def test_social_posts_are_kept_but_labelled_social(self, url: str) -> None:
        """Real sellers -- they answer "where can I get this" -- but the plan
        keeps them out of the retail price table."""
        from bhau.search.listing import Channel

        outcome = stage(metasearch=FakeMetasearch([result(url)])).run(QUERY)

        assert [found.channel for found in outcome.listings] == [Channel.SOCIAL]

    def test_a_shop_is_still_retail(self) -> None:
        from bhau.search.listing import Channel

        meta = FakeMetasearch([result("https://hukut.com/dell-vostro-3520")])
        outcome = stage(metasearch=meta).run(QUERY)

        assert [found.channel for found in outcome.listings] == [Channel.RETAIL]


class TestSellsInNepal:
    """Seen live: browser games, a French forum and a Google help page were 40
    of the 82 "listings" one laptop scan returned."""

    @pytest.mark.parametrize(
        ("url", "title", "content"),
        [
            ("https://poki.com/en/online", "Free Online Games", "Play now"),
            ("https://support.google.com/chrome", "Download Chrome", "How to install"),
            ("https://www.bestbuy.com/dell", "Dell Vostro 15 3520", "$499.99"),
        ],
    )
    def test_a_site_with_no_sign_of_nepal_is_dropped(
        self, url: str, title: str, content: str
    ) -> None:
        meta = FakeMetasearch([result(url, title, content)])
        assert stage(metasearch=meta).run(QUERY).listings == []

    @pytest.mark.parametrize(
        ("url", "title", "content"),
        [
            ("https://nagmani.com.np/dell", "Dell Vostro 15", "In stock"),
            ("https://hukut.com/dell", "Dell Vostro Price in Nepal", ""),
            ("https://hukut.com/dell", "Dell Vostro 15", "Rs. 54,500"),
            ("https://hukut.com/dell", "Dell Vostro 15", "रु ५४,५००"),
        ],
    )
    def test_a_shop_that_shows_it_sells_here_is_kept(
        self, url: str, title: str, content: str
    ) -> None:
        meta = FakeMetasearch([result(url, title, content)])
        assert len(stage(metasearch=meta).run(QUERY).listings) == 1

    def test_a_word_that_merely_contains_rs_is_not_a_price(self) -> None:
        meta = FakeMetasearch([result("https://example.com/x", "Laptop users", "offers for hours")])
        assert stage(metasearch=meta).run(QUERY).listings == []


class TestPagesWithoutProducts:
    def test_they_are_not_fetched_and_cost_no_budget(self) -> None:
        """A store's blog outranks its shelves. Four of five NeoStore results
        on a live run were blog posts, each spending a fetch on nothing."""
        blog = "https://neostore.com.np/blog/laptop-prices"
        product = "https://neostore.com.np/product/1"
        adapter = FakeAdapter("neostore.com.np", [listing(product, "neostore.com.np")])
        adapter.barren = {blog}
        fetcher = FakeFetcher()

        outcome = stage(
            metasearch=FakeMetasearch([result(blog), result(product)]),
            fetcher=fetcher,
            adapters=[adapter],
            max_fetches=1,
        ).run(QUERY)

        assert fetcher.fetched == [product]
        assert not outcome.truncated
        assert len(outcome.listings) == 1


def test_a_scan_searches_every_store_it_can_read() -> None:
    """The regression that hid ITTI: its query was seventh, behind a cap of
    six, so its adapter shipped and never ran."""
    from bhau.extract.query import Variant

    meta = FakeMetasearch()
    full = ProductQuery(
        brand="Asus",
        model="Vivobook 15",
        category="laptop",
        variant=Variant(ram="8GB", storage="512GB"),
        confidence={"brand": 0.9, "model": 0.9},
    )

    stage(metasearch=meta).run(full)

    for store in ("itti.com.np", "neostore.com.np"):
        assert any(f"site:{store}" in query for query in meta.queries), store
