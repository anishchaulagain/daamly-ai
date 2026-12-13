"""Seam: build_listing().

What this catches: turning whatever a store page said into a row the
comparison can trust. Three things decide that -- what the price actually is,
whether there is a price at all, and what condition the item is in.

Conflating a used phone with a new one, or inventing a number for a listing
that never stated one, produces a comparison that is confidently wrong. That
is worse than one that admits a gap.

What this misses: per-site HTML quirks, which belong to each adapter.
"""

from __future__ import annotations

import pytest
from bhau.search.listing import Channel, Condition, build_listing

URL = "https://smartdoko.com/product/1"


def listing(**overrides: object):  # type: ignore[no-untyped-def]
    base: dict[str, object] = {
        "url": URL,
        "title": "Dell Vostro 15 3520",
        "store": "smartdoko.com",
    }
    base.update(overrides)
    return build_listing(**base)  # type: ignore[arg-type]


class TestPrice:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Rs. 55,999", 55_999),
            ("NPR 55999", 55_999),
            ("रु ५५,९९९", 55_999),
            ("45000/-", 45_000),
            ("Rs 1,29,999", 129_999),
        ],
    )
    def test_nepali_price_formats_are_understood(self, text: str, expected: int) -> None:
        """Covers both Western and South Asian grouping, Devanagari digits and
        the trailing-slash form from Kathmandu price tags."""
        assert listing(price_text=text).price_npr == expected

    def test_a_listing_with_a_price_is_marked_disclosed(self) -> None:
        assert listing(price_text="Rs. 55,999").price_disclosed


class TestUndisclosedPrice:
    @pytest.mark.parametrize(
        "text",
        [
            "Price inbox",
            "inbox for price",
            "PM for price",
            "Call for price",
            "Message for rate",
            "मूल्यको लागि इनबक्स गर्नुहोस्",
            "Negotiable",
            "",
        ],
    )
    def test_a_listing_without_a_real_price_is_marked_undisclosed(self, text: str) -> None:
        """Nepali social sellers routinely write 'price inbox' instead of a
        number. Inferring one would put a fabricated figure into a comparison
        the user is about to spend money on.
        """
        row = listing(price_text=text)

        assert row.price_npr is None
        assert not row.price_disclosed

    def test_an_undisclosed_listing_is_excluded_from_price_statistics(self) -> None:
        """It still answers 'where can I get this', but it cannot contribute to
        'what should it cost'."""
        assert not listing(price_text="Price inbox").is_comparable

    def test_a_disclosed_listing_is_comparable(self) -> None:
        assert listing(price_text="Rs. 55,999").is_comparable


class TestCondition:
    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            ("Dell Vostro 15 3520", Condition.UNKNOWN),
            ("Dell Vostro 3520 (Brand New, Sealed)", Condition.NEW),
            ("Used Dell Vostro 3520", Condition.USED),
            ("Dell Vostro 3520 - second hand", Condition.USED),
            ("Dell Vostro 3520 refurbished", Condition.REFURBISHED),
            ("Dell Vostro 3520 (pre-owned)", Condition.USED),
        ],
    )
    def test_condition_is_read_from_the_title(self, title: str, expected: Condition) -> None:
        """Hamrobazaar carries new and used side by side. Pricing a used
        machine against a new one is the fastest way to a meaningless
        comparison."""
        assert listing(title=title).condition is expected

    def test_an_explicit_condition_overrides_the_title(self) -> None:
        """A store that states condition in a dedicated field is more reliable
        than a word in a title."""
        row = listing(title="Used Dell Vostro 3520", condition=Condition.NEW)

        assert row.condition is Condition.NEW


class TestLandedCost:
    def test_shipping_is_added_to_the_price(self) -> None:
        """The cheapest listing is not the cheapest purchase. Outside-valley
        delivery can move the ranking."""
        row = listing(price_text="Rs. 55,999", shipping_npr=500)

        assert row.landed_cost_npr == 56_499

    def test_free_shipping_leaves_the_price_unchanged(self) -> None:
        assert listing(price_text="Rs. 55,999", shipping_npr=0).landed_cost_npr == 55_999

    def test_unknown_shipping_is_not_assumed_free(self) -> None:
        """Treating unknown as zero makes a listing look cheaper than it may
        be, and the ranking would quietly favour whichever store is least
        forthcoming."""
        row = listing(price_text="Rs. 55,999")

        assert row.shipping_npr is None
        assert row.landed_cost_npr == 55_999
        assert not row.shipping_known

    def test_an_undisclosed_price_has_no_landed_cost(self) -> None:
        assert listing(price_text="Price inbox").landed_cost_npr is None


class TestProvenance:
    def test_listings_default_to_the_retail_channel(self) -> None:
        assert listing().channel is Channel.RETAIL

    def test_the_observation_time_is_recorded(self) -> None:
        """A price is only true at a moment. Without a timestamp, a stale row
        is indistinguishable from a fresh one."""
        assert listing().observed_at is not None
