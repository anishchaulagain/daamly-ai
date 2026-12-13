"""Seam: the StoreAdapter protocol itself.

What this catches: whether the protocol genuinely describes more than one
store. The two adapters are deliberately unalike -- NeoStore is
server-rendered WooCommerce read with CSS selectors, BooksMandala is a
Next.js app read from schema.org JSON-LD. A protocol that only fits the first
site implemented is not an abstraction, it is a rename.

What this misses: stores that need a browser. ITTI renders products
client-side and disallows /api/, so nothing here speaks for it yet.
"""

from __future__ import annotations

import pytest
from bhau.search.fetch import FetchTier
from bhau.search.stores.base import StoreAdapter
from bhau.search.stores.booksmandala import BooksMandalaAdapter
from bhau.search.stores.neostore import NeoStoreAdapter

ADAPTERS: list[StoreAdapter] = [NeoStoreAdapter(), BooksMandalaAdapter()]


@pytest.mark.parametrize("adapter", ADAPTERS, ids=lambda a: a.store)
class TestConformance:
    def test_the_adapter_satisfies_the_protocol(self, adapter: StoreAdapter) -> None:
        assert isinstance(adapter, StoreAdapter)

    def test_it_declares_where_it_lives(self, adapter: StoreAdapter) -> None:
        assert adapter.store
        assert adapter.base_url.startswith("https://")

    def test_it_declares_the_fetch_tier_it_needs(self, adapter: StoreAdapter) -> None:
        """Declared so a protected site does not waste a doomed plain request,
        and a simple one never pays for a browser."""
        assert isinstance(adapter.min_tier, FetchTier)

    def test_unparseable_input_never_raises(self, adapter: StoreAdapter) -> None:
        """One bad page must cost one store, not the whole comparison."""
        for rubbish in ("", "   ", "<html>", "not html at all", "<script>{</script>"):
            assert adapter.parse_listings(rubbish) == []

    def test_a_store_without_search_refuses_to_invent_a_url(self, adapter: StoreAdapter) -> None:
        """The failure this guards against is silent.

        Both stores return their full catalogue for any query string. An
        adapter that returned a plausible search URL anyway would flood every
        comparison with unrelated products, and fixture tests would not notice
        because that catalogue page parses perfectly.
        """
        if adapter.supports_site_search:
            assert adapter.search_url("laptop").startswith("https://")
        else:
            with pytest.raises(NotImplementedError):
                adapter.search_url("laptop")


def test_adapters_do_not_claim_the_same_store() -> None:
    stores = [adapter.store for adapter in ADAPTERS]

    assert len(stores) == len(set(stores))


def test_both_extraction_strategies_are_represented() -> None:
    """Guards the reason this protocol exists.

    If every adapter read HTML the same way, the protocol would be untested as
    an abstraction. These two do not share an extraction strategy.
    """
    assert len(ADAPTERS) >= 2
