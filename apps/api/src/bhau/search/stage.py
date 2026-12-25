"""Stage 4 -- search.

Turns a ProductQuery into listings, running the two lanes the plan calls for:
metasearch for breadth, store adapters for precision.

Most of the judgement here is restraint. The stage declines to search on a
guess, refuses to fetch the same page twice, caps how much traffic one scan
can generate, and keeps a broken store from costing the comparison.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlparse

from bhau.extract.query import ProductQuery
from bhau.extract.search_terms import build_query_strings
from bhau.search.fetch import FetchTier
from bhau.search.listing import Channel, Listing, build_listing
from bhau.search.searxng import SearchResult
from bhau.search.stores.base import StoreAdapter

logger = logging.getLogger(__name__)

# How many of Stage 3's phrasings to actually fire.
#
# It generates a dozen or more, including one per store. Firing all of them on
# every scan is a lot of traffic for diminishing returns, since the first few
# are the most specific.
DEFAULT_MAX_QUERIES = 6

# Upper bound on page fetches per scan.
#
# Without it, one scan could fetch every result of every phrasing -- hundreds
# of requests against stores we are trying to be light on.
DEFAULT_MAX_FETCHES = 20


class Metasearch(Protocol):
    def search(self, query: str, *, limit: int = 20) -> list[SearchResult]: ...


class PageFetcher(Protocol):
    def get(self, url: str, min_tier: FetchTier = FetchTier.SIMPLE) -> object: ...


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    """Everything one search run produced, including what it could not do."""

    listings: list[Listing] = field(default_factory=list)
    searched_stores: list[str] = field(default_factory=list)
    failures: dict[str, str] = field(default_factory=dict)
    """Store host to the reason it contributed nothing.

    Reported rather than swallowed: 'no results from 9 stores' and 'no results
    from 2 stores, 7 failed' are different answers, and the user deserves the
    second one.
    """

    skipped: bool = False
    """True when the query was too uncertain to spend requests on."""

    truncated: bool = False
    """True when a cap stopped the search before it ran out of results."""

    @property
    def comparable_listings(self) -> list[Listing]:
        """Listings that may contribute to price statistics."""
        return [listing for listing in self.listings if listing.is_comparable]


class SearchStage:
    """Finds listings for a product across Nepali retail."""

    def __init__(
        self,
        metasearch: Metasearch,
        fetcher: PageFetcher,
        adapters: Sequence[StoreAdapter] = (),
        *,
        max_queries: int = DEFAULT_MAX_QUERIES,
        max_fetches: int = DEFAULT_MAX_FETCHES,
    ) -> None:
        self._metasearch = metasearch
        self._fetcher = fetcher
        self._adapters = {_canonical_host(a.store): a for a in adapters}
        self._max_queries = max_queries
        self._max_fetches = max_fetches

    def run(self, query: ProductQuery) -> SearchOutcome:
        """Search for a product."""
        if query.needs_confirmation:
            # Searching on a guess spends real requests and returns prices for
            # whatever the guess happened to be.
            logger.info("search skipped; query needs confirmation: %s", query.uncertain_fields)
            return SearchOutcome(skipped=True)

        queries = build_query_strings(query)[: self._max_queries]
        if not queries:
            return SearchOutcome(skipped=True)

        results = self._gather_results(queries)

        listings: list[Listing] = []
        searched: list[str] = []
        failures: dict[str, str] = {}
        seen_urls: set[str] = set()
        fetches = 0
        truncated = False

        for result in results:
            if result.url in seen_urls:
                continue
            seen_urls.add(result.url)

            host = _canonical_host(urlparse(result.url).netloc)
            adapter = self._adapters.get(host)

            if adapter is None:
                if _is_not_a_seller(host):
                    # Seen live: a YouTube unboxing, a Wikipedia article and a
                    # stock-price page all came back for a laptop query, and
                    # the unboxing was matched as the product. None of them
                    # sells anything.
                    continue

                if not _sells_in_nepal(result, host):
                    # Also seen live: browser games, a French forum and a
                    # Google help page, 40 of one scan's 82 listings.
                    continue

                # A store nobody wrote an adapter for still has a title and a
                # snippet, and the snippet usually carries the price.
                # Discarding it would throw away the long tail entirely.
                listings.append(_from_search_result(result, host))
                continue

            if not adapter.has_products(result.url):
                continue

            if fetches >= self._max_fetches:
                truncated = True
                break

            fetches += 1
            found, error = self._fetch_and_parse(adapter, result.url)

            if error is not None:
                failures.setdefault(adapter.store, error)
                continue

            if adapter.store not in searched:
                searched.append(adapter.store)
            listings.extend(found)

        return SearchOutcome(
            listings=_deduplicate(listings),
            searched_stores=searched,
            failures=failures,
            truncated=truncated,
        )

    def _gather_results(self, queries: Sequence[str]) -> list[SearchResult]:
        results: list[SearchResult] = []
        for query in queries:
            try:
                results.extend(self._metasearch.search(query))
            except Exception as exc:  # metasearch is one lane of two
                logger.warning("metasearch failed for %r: %s", query, exc)
        return results

    def _fetch_and_parse(self, adapter: StoreAdapter, url: str) -> tuple[list[Listing], str | None]:
        try:
            response = self._fetcher.get(url, min_tier=adapter.min_tier)
        except Exception as exc:
            # One broken store must not cost the comparison. A scan across
            # nine stores should lose one, not all nine.
            logger.info("fetch failed for %s: %s", url, exc)
            return [], f"{type(exc).__name__}: {exc}"

        html = getattr(response, "html", "") or ""
        return adapter.parse_listings(html, source_url=url), None


def _canonical_host(host: str) -> str:
    """Strip the www prefix so both forms of a site match one adapter.

    Search engines return both, and treating them as different stores would
    double-count every listing.
    """
    host = host.lower().strip()
    return host[4:] if host.startswith("www.") else host


def _from_search_result(result: SearchResult, host: str) -> Listing:
    """Build a listing from a metasearch result alone.

    Lower fidelity than an adapter by necessity: the price, if any, comes from
    the snippet. A result with no readable price is still recorded, because it
    answers "where can I get this" even when it cannot answer "what should it
    cost".
    """
    return build_listing(
        url=result.url,
        title=result.title or host,
        store=host,
        price_text=result.snippet,
        channel=Channel.SOCIAL if _matches(host, _SOCIAL_HOSTS) else Channel.RETAIL,
    )


# Sites that come back for product queries and sell nothing: video, reference,
# finance and discussion. Matched on the registrable domain, so subdomains
# ("en.wikipedia.org", "m.youtube.com") are covered.
_NOT_A_SELLER_HOSTS = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "wikipedia.org",
        "finance.yahoo.com",
        "reddit.com",
        "quora.com",
        "linkedin.com",
        "pinterest.com",
        "twitter.com",
        "x.com",
        # Nepali tech news and review sites. They publish "price in Nepal"
        # articles that rank highly for exactly these queries, and the price
        # in them is indicative, not an offer anyone will honour. Seen live:
        # thenepalicomment.com's "Specs & Indicative Price" article was the
        # headline "best price" at Rs 50,000 -- Rs 19,000 under the cheapest
        # actual shop.
        "thenepalicomment.com",
        "gadgetbytenepal.com",
        "techsansar.com",
        "techpana.com",
        "ictsamachar.com",
        "nepalitelecom.com",
        "techlekh.com",
    }
)

# Social commerce. Real sellers, and the plan is explicit that they are kept
# out of the retail price table: posts go stale, prices hide in comments, and
# "price inbox" is common. They answer "where can I get this", not "what
# should it cost".
_SOCIAL_HOSTS = frozenset(
    {"facebook.com", "fb.com", "instagram.com", "tiktok.com", "m.facebook.com"}
)


def _matches(host: str, domains: frozenset[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _is_not_a_seller(host: str) -> bool:
    return _matches(host, _NOT_A_SELLER_HOSTS)


# How a shop outside .np shows it sells here: it names the country, or prices
# in its currency. hukut.com and hamrobazaar.com are both real cases.
_NEPAL = re.compile(r"nepal|नेपाल|\bnpr\b|\brs\b|रु|रू", re.IGNORECASE)


def _sells_in_nepal(result: SearchResult, host: str) -> bool:
    """Whether a result from a store we do not know could be a Nepali seller.

    Search engines pad thin results with whatever they have. A shop that
    neither sits on .np nor mentions Nepal or rupees is not one the user can
    buy from, however good its title looks.
    """
    if host.endswith(".np") or _matches(host, _SOCIAL_HOSTS):
        return True
    return _NEPAL.search(f"{result.url} {result.title} {result.snippet}") is not None


def _deduplicate(listings: Sequence[Listing]) -> list[Listing]:
    seen: set[str] = set()
    out: list[Listing] = []
    for listing in listings:
        if listing.url in seen:
            continue
        seen.add(listing.url)
        out.append(listing)
    return out
