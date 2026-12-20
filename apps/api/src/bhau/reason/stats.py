"""Stage 6 -- what the prices actually say.

Every number a user sees is computed here, never generated. The LLM in
:mod:`bhau.reason.verdict` explains this table; it does not produce it. A
model asked to find the cheapest option will sometimes get arithmetic wrong,
and a comparison that misreports a price is worse than no comparison, because
the user is about to spend money on the strength of it.

Three judgements shape the output, and all three are about refusing to average
away a difference that matters:

**Like is compared with like.** A median across new and used units describes
nothing that exists. Used and refurbished stock is priced and reported
separately rather than being blended into a headline that would be too low for
a new unit and too high for a used one.

**The cheapest listing is not the cheapest purchase.** Ranking is on landed
cost. Where shipping is unstated it is *not* treated as free -- that would
quietly favour whichever store says least about delivery -- so the row is
ranked on what it stated and flagged as incomplete.

**An impossible price is a bug, not a bargain.** A laptop at a tenth of the
median is a mis-parsed number or an accessory that slipped past matching.
Flagged and excluded from the statistics, never silently averaged in.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from statistics import median

from bhau.match.match import Match, MatchOutcome
from bhau.search.listing import Channel, Condition, Listing

from .drivers import DriverEvidence, detect_drivers

logger = logging.getLogger(__name__)

# How far below the median a price must sit to be treated as an error rather
# than a deal.
#
# Set against what the failures actually look like: a charger among laptops is
# 2% of the median, a mis-read "1,29,999" parsed as 1 is far less. A genuine
# Nepali bargain -- grey import, no bill, cash only -- lands around 70-80% of
# the median and must survive. There is a wide, empty gap between those, and
# this sits in it.
OUTLIER_FLOOR = 0.35

# The same in the other direction, for a price with a digit too many.
OUTLIER_CEILING = 3.0

# Below this many priced listings, a median is a number with a false air of
# authority.
MIN_SAMPLE_FOR_STATISTICS = 3


@dataclass(frozen=True, slots=True)
class PricedRow:
    """One row of the comparison, with everything the UI needs to render it."""

    match: Match
    drivers: list[DriverEvidence] = field(default_factory=list)
    delta_vs_best_npr: int = 0
    """How much more than the best landed cost this one costs. 0 is the best
    row itself."""

    is_outlier: bool = False
    """Excluded from the statistics as implausible. Still shown, because a
    user who can see the row can judge it; one who cannot cannot."""

    @property
    def listing(self) -> Listing:
        return self.match.listing

    @property
    def landed_npr(self) -> int:
        """What the buyer pays, as far as the listing stated it."""
        return self.listing.landed_cost_npr or 0

    @property
    def shipping_known(self) -> bool:
        return self.listing.shipping_known

    @property
    def is_best(self) -> bool:
        return self.delta_vs_best_npr == 0 and not self.is_outlier


@dataclass(frozen=True, slots=True)
class PriceSummary:
    """The shape of the market for one product, in one condition."""

    count: int = 0
    low_npr: int | None = None
    median_npr: int | None = None
    high_npr: int | None = None

    @property
    def spread_npr(self) -> int | None:
        if self.low_npr is None or self.high_npr is None:
            return None
        return self.high_npr - self.low_npr

    @property
    def spread_pct(self) -> float | None:
        """The spread as a percentage of the cheapest offer.

        Expressed against the low rather than the median because that is the
        question being asked: how much more than the best price is the worst?
        """
        if self.low_npr is None or self.high_npr is None or self.low_npr == 0:
            return None
        return round((self.high_npr - self.low_npr) / self.low_npr * 100, 1)

    @property
    def is_meaningful(self) -> bool:
        """Whether there are enough offers for the median to mean anything."""
        return self.count >= MIN_SAMPLE_FOR_STATISTICS


@dataclass(frozen=True, slots=True)
class PriceTable:
    """Everything Stage 6 computed, and everything it could not."""

    rows: list[PricedRow] = field(default_factory=list)
    """New and unknown-condition offers, cheapest landed cost first."""

    social_rows: list[PricedRow] = field(default_factory=list)
    """Facebook, Instagram and TikTok posts for the product.

    Never ranked against the retail rows and never counted in the summary.
    Social prices go stale, hide in comments, or are "price inbox"; the plan
    gives them their own panel because blending them in makes the headline
    price a claim nobody can check.
    """

    used_rows: list[PricedRow] = field(default_factory=list)
    """Used and refurbished offers, kept apart so neither distorts the other."""

    undisclosed_rows: list[PricedRow] = field(default_factory=list)
    """Offers that stated no price.

    They answer "where can I get this" and cannot answer "what should it
    cost". Carried so the UI can say "and 4 more without a stated price"
    rather than appearing to have found fewer sellers than it did.
    """

    summary: PriceSummary = field(default_factory=PriceSummary)
    used_summary: PriceSummary = field(default_factory=PriceSummary)

    variant_rows: list[PricedRow] = field(default_factory=list)
    """Different configurations of the same model, priced but never ranked
    against the main table."""

    @property
    def best(self) -> PricedRow | None:
        """The cheapest offer we are willing to stand behind.

        Not simply the first row. Rows are ordered by what the buyer pays, so
        a mis-parsed price sorts to the top -- and the whole point of flagging
        it is that it must not become the recommendation.
        """
        return next((row for row in self.rows if not row.is_outlier), None)

    @property
    def has_prices(self) -> bool:
        return bool(self.rows or self.used_rows)

    @property
    def has_used_stock(self) -> bool:
        return bool(self.used_rows)

    @property
    def shipping_incomplete(self) -> bool:
        """Whether the ranking rests on at least one unstated shipping cost.

        The UI needs to say so. A best price that excludes an unknown delivery
        charge is a best price with a caveat, and the caveat is the kind that
        reorders the table once it is known.
        """
        return any(not row.shipping_known for row in self.rows)


def _summarise(rows: list[PricedRow]) -> PriceSummary:
    """Statistics over rows already filtered to one condition and no outliers."""
    prices = [row.landed_npr for row in rows]
    if not prices:
        return PriceSummary()

    return PriceSummary(
        count=len(prices),
        low_npr=min(prices),
        median_npr=int(median(prices)),
        high_npr=max(prices),
    )


def _flag_outliers(rows: list[PricedRow]) -> list[PricedRow]:
    """Mark prices too far from the median to be real.

    The median is taken over the unfiltered set deliberately. It is the
    robust statistic -- one absurd value among several sound ones barely
    moves it -- which is exactly why it can be used to find the absurd value.
    That breaks down when most of the sample is wrong, but a product where
    most listings are mis-parsed has a bigger problem than its statistics.
    """
    if len(rows) < MIN_SAMPLE_FOR_STATISTICS:
        # With two listings there is no majority to be the odd one out of.
        # Flagging either would be a coin toss presented as a judgement.
        return rows

    middle = median(row.landed_npr for row in rows)
    if middle <= 0:
        return rows

    flagged = []
    for row in rows:
        ratio = row.landed_npr / middle
        outlier = ratio < OUTLIER_FLOOR or ratio > OUTLIER_CEILING
        if outlier:
            logger.info(
                "price outlier: %s at Rs %d against a median of Rs %d",
                row.listing.url,
                row.landed_npr,
                middle,
            )
        flagged.append(
            PricedRow(
                match=row.match,
                drivers=row.drivers,
                delta_vs_best_npr=row.delta_vs_best_npr,
                is_outlier=outlier,
            )
        )
    return flagged


def _rank(rows: list[PricedRow]) -> list[PricedRow]:
    """Order by landed cost and fill in the delta against the best offer.

    Outliers sort by price like anything else but cannot *be* the best offer,
    so the delta is measured from the cheapest row we are willing to stand
    behind.
    """
    ordered = sorted(rows, key=lambda row: row.landed_npr)

    sound = [row for row in ordered if not row.is_outlier]
    if not sound:
        return ordered

    best = sound[0].landed_npr

    return [
        PricedRow(
            match=row.match,
            drivers=row.drivers,
            delta_vs_best_npr=row.landed_npr - best,
            is_outlier=row.is_outlier,
        )
        for row in ordered
    ]


def _to_row(match: Match) -> PricedRow:
    return PricedRow(match=match, drivers=detect_drivers(match.listing))


def build_price_table(outcome: MatchOutcome) -> PriceTable:
    """Turn matched listings into the comparison a user is shown.

    Takes the output of Stage 5 whole: what it judged comparable sets the
    price, and what it judged a variant is priced alongside without being
    allowed to influence the headline.
    """
    priced: list[PricedRow] = []
    used: list[PricedRow] = []
    undisclosed: list[PricedRow] = []

    social: list[PricedRow] = []

    for match in outcome.comparable:
        row = _to_row(match)

        if match.listing.channel is Channel.SOCIAL:
            social.append(row)
        elif not match.listing.price_disclosed:
            undisclosed.append(row)
        elif match.listing.condition in (Condition.USED, Condition.REFURBISHED):
            used.append(row)
        else:
            priced.append(row)

    rows = _rank(_flag_outliers(priced))
    used_rows = _rank(_flag_outliers(used))

    variant_rows = _rank(
        [_to_row(match) for match in outcome.variants if match.listing.price_disclosed]
    )

    table = PriceTable(
        rows=rows,
        social_rows=social,
        used_rows=used_rows,
        undisclosed_rows=undisclosed,
        summary=_summarise([row for row in rows if not row.is_outlier]),
        used_summary=_summarise([row for row in used_rows if not row.is_outlier]),
        variant_rows=variant_rows,
    )

    logger.info(
        "priced %d new, %d used, %d without a price, %d variants",
        len(rows),
        len(used_rows),
        len(undisclosed),
        len(variant_rows),
    )
    return table
