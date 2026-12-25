"""What every store adapter has to provide.

Adapters differ widely -- WooCommerce, bespoke PHP, classifieds -- so the
protocol stays narrow: parse a page into listings, and say honestly what the
store can and cannot do.

That honesty is the point of ``supports_site_search``. A store whose search
parameter is silently ignored will happily return its homepage for every
query, and the HTML parses perfectly, so nothing downstream notices. An
adapter that declares it cannot search sends discovery through metasearch
instead -- which is why the search stage has two lanes.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from bhau.search.fetch import FetchTier
from bhau.search.listing import Listing


@runtime_checkable
class StoreAdapter(Protocol):
    """One Nepali retailer."""

    store: str
    """Canonical host, used to attribute listings."""

    base_url: str

    min_tier: FetchTier
    """Lowest fetch tier known to work for this store.

    Declared so a site known to sit behind TLS fingerprinting does not waste a
    doomed plain request first, and so a simple site never pays for a browser.
    """

    supports_site_search: bool
    """Whether the store has a URL-based search that actually filters."""

    def has_products(self, url: str) -> bool:
        """Whether a page at this URL could carry products we can read.

        Asked before fetching. Metasearch ranks a store's blog above its
        shelves, and each such page would spend one of the scan's few fetches
        to say nothing.
        """
        ...

    def parse_listings(self, html: str, source_url: str = "") -> list[Listing]:
        """Extract every product on a page. Never raises on bad markup."""
        ...

    def search_url(self, query: str) -> str:
        """URL that searches this store.

        Raises:
            NotImplementedError: when ``supports_site_search`` is False.
        """
        ...
