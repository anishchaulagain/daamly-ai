"""Seam: build_price_table().

What this catches: every number the user is shown. The plan is explicit that
this stage computes rather than generates -- the LLM explains this table and
never produces it -- so an error here is an error no downstream prose can
correct, and the user is about to spend money on the strength of it.

Three failures are worth more than the rest put together: blending used stock
into a new-product headline, ranking on a sticker price that excludes
delivery, and averaging in a price that is obviously a parsing bug.

What this misses: whether the listings are the same product at all. That is
Stage 5's job, and this stage takes its verdict as given.
"""

from __future__ import annotations

from bhau.match.match import Match, MatchOutcome, MatchVerdict
from bhau.reason.stats import OUTLIER_FLOOR, build_price_table
from bhau.search.listing import Condition, Listing


def match(
    price: int | None,
    *,
    url: str | None = None,
    title: str = "Dell Vostro 15 3520 Laptop",
    verdict: MatchVerdict = MatchVerdict.LIKELY,
    **overrides: object,
) -> Match:
    base: dict[str, object] = {
        "url": url or f"https://neostore.com.np/p/{price}",
        "title": title,
        "store": "neostore.com.np",
        "price_npr": price,
    }
    base.update(overrides)
    return Match(
        listing=Listing(**base),  # type: ignore[arg-type]
        verdict=verdict,
        confidence=0.9,
        reasons=["Model present in the title"],
    )


def outcome(*matches: Match, variants: list[Match] | None = None) -> MatchOutcome:
    return MatchOutcome(comparable=list(matches), variants=variants or [])


class TestRanking:
    def test_rows_are_ordered_by_what_the_buyer_pays(self) -> None:
        table = build_price_table(outcome(match(130_000), match(118_000), match(126_000)))

        assert [row.landed_npr for row in table.rows] == [118_000, 126_000, 130_000]
        assert table.best is not None
        assert table.best.landed_npr == 118_000

    def test_delivery_can_reorder_the_table(self) -> None:
        """The cheapest listing is not the cheapest purchase. Outside-valley
        delivery is real money and routinely flips the top two rows."""
        table = build_price_table(
            outcome(
                match(118_000, url="https://a/dear-delivery", shipping_npr=9_000),
                match(120_000, url="https://a/free-delivery", shipping_npr=0),
            )
        )

        assert table.best is not None
        assert table.best.listing.url == "https://a/free-delivery"

    def test_each_row_states_its_gap_to_the_best(self) -> None:
        table = build_price_table(outcome(match(118_000), match(130_000)))

        assert [row.delta_vs_best_npr for row in table.rows] == [0, 12_000]

    def test_unstated_delivery_is_not_treated_as_free(self) -> None:
        """Treating unknown as zero makes a listing look cheaper than it may
        be, and quietly favours whichever store says least about delivery."""
        table = build_price_table(
            outcome(
                match(118_000, url="https://a/silent"),
                match(120_000, url="https://a/stated", shipping_npr=0),
            )
        )

        assert table.shipping_incomplete, "a ranking resting on an unknown must say so"
        assert table.best is not None
        assert not table.best.shipping_known


class TestConditionSeparation:
    def test_used_stock_does_not_set_the_headline_price(self) -> None:
        """A median across new and used describes nothing that exists -- too
        low for a new unit, too high for a used one."""
        table = build_price_table(
            outcome(
                match(126_000),
                match(130_000),
                match(118_000),
                match(72_000, url="https://a/used", condition=Condition.USED),
            )
        )

        assert table.best is not None
        assert table.best.landed_npr == 118_000
        assert [row.landed_npr for row in table.used_rows] == [72_000]

    def test_used_stock_is_still_priced_and_summarised(self) -> None:
        """Kept, not discarded. A used unit at half price is exactly what a
        price-conscious buyer opened this for."""
        table = build_price_table(
            outcome(
                *(
                    match(price, url=f"https://a/u{price}", condition=Condition.USED)
                    for price in (72_000, 78_000, 85_000)
                )
            )
        )

        assert table.used_summary.count == 3
        assert table.used_summary.median_npr == 78_000
        assert table.summary.count == 0

    def test_refurbished_is_kept_out_of_the_new_table_too(self) -> None:
        table = build_price_table(
            outcome(match(118_000), match(95_000, condition=Condition.REFURBISHED))
        )

        assert [row.landed_npr for row in table.rows] == [118_000]
        assert len(table.used_rows) == 1


class TestOutliers:
    def test_an_impossible_price_is_flagged_not_averaged_in(self) -> None:
        """A laptop at Rs 2,350 is a charger that slipped past matching or a
        mis-parsed number. Either way it is a bug, and letting it set the
        best price tells the user they can buy a laptop for the price of a
        cable."""
        table = build_price_table(
            outcome(
                match(126_000),
                match(130_000),
                match(118_000),
                match(2_350, url="https://a/wrong"),
            )
        )

        assert table.best is not None
        assert table.best.landed_npr == 118_000

        flagged = [row for row in table.rows if row.is_outlier]
        assert [row.landed_npr for row in flagged] == [2_350]

    def test_an_outlier_is_excluded_from_the_statistics(self) -> None:
        table = build_price_table(
            outcome(match(126_000), match(130_000), match(118_000), match(2_350))
        )

        assert table.summary.low_npr == 118_000
        assert table.summary.count == 3

    def test_an_outlier_is_still_shown(self) -> None:
        """A user who can see the row can judge it. One who cannot, cannot."""
        table = build_price_table(
            outcome(match(126_000), match(130_000), match(118_000), match(2_350))
        )

        assert any(row.landed_npr == 2_350 for row in table.rows)

    def test_a_genuine_nepali_bargain_survives(self) -> None:
        """Grey import, no bill, cash only lands around 70-80% of the median.
        A filter that strips those strips the entire point of the product."""
        table = build_price_table(
            outcome(match(126_000), match(130_000), match(92_000, url="https://a/grey"))
        )

        assert table.best is not None
        assert table.best.landed_npr == 92_000
        assert not table.best.is_outlier

    def test_the_floor_sits_clear_of_both(self) -> None:
        """The threshold is only defensible if there is daylight between the
        cheapest real deal and the dearest bug."""
        assert OUTLIER_FLOOR < 0.70, "would strip legitimate grey-import pricing"
        assert OUTLIER_FLOOR > 0.05, "would admit an accessory priced among laptops"

    def test_two_listings_are_not_enough_to_call_one_wrong(self) -> None:
        """With two prices there is no majority to be the odd one out of.
        Flagging either is a coin toss presented as a judgement."""
        table = build_price_table(outcome(match(126_000), match(2_350)))

        assert not any(row.is_outlier for row in table.rows)


class TestSummary:
    def test_the_spread_is_measured_against_the_cheapest_offer(self) -> None:
        """The question is how much more than the best price the worst one
        is, which is the number a buyer acts on."""
        table = build_price_table(outcome(match(100_000), match(120_000), match(110_000)))

        assert table.summary.low_npr == 100_000
        assert table.summary.high_npr == 120_000
        assert table.summary.spread_npr == 20_000
        assert table.summary.spread_pct == 20.0

    def test_a_median_over_two_listings_is_not_called_meaningful(self) -> None:
        """Two prices produce a median with a false air of authority."""
        table = build_price_table(outcome(match(118_000), match(130_000)))

        assert not table.summary.is_meaningful

    def test_an_empty_outcome_is_not_an_error(self) -> None:
        table = build_price_table(MatchOutcome())

        assert table.rows == []
        assert table.best is None
        assert not table.has_prices
        assert table.summary.spread_pct is None


class TestUndisclosedPrices:
    def test_a_listing_without_a_price_is_kept_apart(self) -> None:
        """'Price inbox' is most of social commerce. It answers where to get
        the thing and cannot answer what it should cost, and no number may be
        invented for it."""
        table = build_price_table(outcome(match(118_000), match(None, url="https://a/inbox")))

        assert [row.landed_npr for row in table.rows] == [118_000]
        assert len(table.undisclosed_rows) == 1

    def test_undisclosed_listings_do_not_enter_the_statistics(self) -> None:
        table = build_price_table(
            outcome(match(118_000), match(126_000), match(130_000), match(None))
        )

        assert table.summary.count == 3


class TestVariants:
    def test_variants_are_priced_but_never_rank_against_the_main_table(self) -> None:
        """'The 128GB is Rs 27,000 less' is worth knowing and must not be the
        headline, because it is a different product."""
        table = build_price_table(
            outcome(
                match(162_000),
                variants=[match(135_000, url="https://a/128gb", verdict=MatchVerdict.VARIANT)],
            )
        )

        assert table.best is not None
        assert table.best.landed_npr == 162_000
        assert [row.landed_npr for row in table.variant_rows] == [135_000]
        assert table.summary.count == 1


class TestDrivers:
    def test_every_row_carries_the_drivers_behind_its_price(self) -> None:
        """The cheapest row is usually cheapest for a reason, and the reason
        is often one the buyer would have paid to avoid."""
        table = build_price_table(
            outcome(
                match(171_500, title="iPhone 15 Pro 256GB - HK Version, No Warranty"),
                match(189_000, title="iPhone 15 Pro 256GB - Official Warranty, VAT bill"),
            )
        )

        cheapest, dearest = table.rows
        assert {found.driver.value for found in cheapest.drivers} >= {
            "grey_import",
            "no_warranty",
        }
        assert {found.driver.value for found in dearest.drivers} >= {
            "official_warranty",
            "vat_bill",
        }


class TestSocialListings:
    def test_social_posts_never_set_the_price(self) -> None:
        """A Facebook post at Rs 40,000 is a claim nobody can check: it may be
        a year old, or the real price may be "inbox". The plan gives social
        sellers their own panel for exactly this reason."""
        from bhau.search.listing import Channel

        table = build_price_table(
            outcome(
                match(118_000),
                match(126_000),
                match(40_000, url="https://facebook.com/p/1", channel=Channel.SOCIAL),
            )
        )

        assert table.best is not None
        assert table.best.landed_npr == 118_000
        assert table.summary.count == 2
        assert [row.landed_npr for row in table.social_rows] == [40_000]
