"""Quality gate: labelled product pairs.

The plan names this the gate for Stage 5, and it is a different kind of test
from the unit tests next door. Those pin individual rules. This asks the only
question a user cares about: **of the listings we put in the price table, what
fraction are actually the product they photographed?**

Two numbers, and both are needed:

- **Precision** on the comparable bucket. The one that must hold, because a
  wrong row is acted on. A user told a laptop costs Rs 2,350 goes and tries to
  buy it.
- **Recall** on pairs labelled the same product. Only here to stop precision
  being gamed: a matcher that rejects everything scores perfect precision and
  is worthless. Without this floor the gate would reward exactly the wrong
  behaviour.

Cases are drawn from how Nepali stores actually write titles -- grey-import
disclaimers, 8/128 shorthand, dropped screen sizes, Hamrobazaar used units --
not from clean manufacturer catalogue names, because those are not what the
search stage returns.

A case labelled with a KNOWN GAP in its ``why`` is one the matcher is
expected to get wrong today. It stays in the set and counts against the score
rather than being excluded, so the gate measures the matcher rather than the
fixtures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from bhau.extract.query import Identifiers, ProductQuery, Variant
from bhau.match.match import MIN_COMPARABLE_CONFIDENCE, MatchVerdict, match_listing
from bhau.search.listing import Condition, Listing

GOLDEN_PAIRS = Path(__file__).parent / "fixtures" / "golden_pairs.json"

# A wrong row costs more than a missing one, but a matcher that returns
# nothing is not a matcher.
MIN_PRECISION = 0.90
MIN_RECALL = 0.80

# Variants are not part of the precision gate -- they never reach the price
# table -- but misfiling them is still a visible error, so they are held to a
# looser floor of their own.
MIN_VARIANT_ACCURACY = 0.80


class Case(NamedTuple):
    id: str
    query: ProductQuery
    listing: Listing
    expect: str
    why: str


def _load() -> list[Case]:
    raw: list[dict[str, Any]] = json.loads(GOLDEN_PAIRS.read_text(encoding="utf-8"))
    return [
        Case(
            id=case["id"],
            query=_query(case["query"]),
            listing=_listing(case["id"], case["listing"]),
            expect=case["expect"],
            why=case["why"],
        )
        for case in raw
    ]


def _query(spec: dict[str, Any]) -> ProductQuery:
    return ProductQuery(
        brand=spec.get("brand"),
        model=spec.get("model"),
        category=spec.get("category"),
        variant=Variant(
            storage=spec.get("storage"),
            ram=spec.get("ram"),
            color=spec.get("color"),
            cpu=spec.get("cpu"),
        ),
        identifiers=Identifiers(ean=spec.get("ean"), upc=spec.get("upc"), mpn=spec.get("mpn")),
    )


def _listing(case_id: str, spec: dict[str, Any]) -> Listing:
    return Listing(
        url=f"https://{spec['store']}/p/{case_id}",
        title=spec["title"],
        store=spec["store"],
        price_npr=spec.get("price_npr"),
        ean=spec.get("ean"),
        condition=Condition(spec.get("condition", "unknown")),
    )


CASES = _load()


def _bucket(case: Case) -> str:
    """What the matcher decided, in the labels the fixtures use."""
    result = match_listing(case.query, case.listing)

    if result.verdict is MatchVerdict.VARIANT:
        return "variant"
    if result.is_comparable and result.confidence >= MIN_COMPARABLE_CONFIDENCE:
        return "same"
    return "different"


def test_the_set_is_large_and_balanced_enough_to_mean_something() -> None:
    """A gate computed over six cases is noise.

    Equally, a set of nothing but obvious rejections would pass precision
    while proving nothing, so both labels have to be represented.
    """
    assert len(CASES) >= 30
    assert len({case.id for case in CASES}) == len(CASES), "duplicate case ids"

    labels = {case.expect for case in CASES}
    assert labels == {"same", "variant", "different"}
    assert sum(case.expect == "same" for case in CASES) >= 10


def test_precision_on_the_price_table() -> None:
    """The gate that matters. Every failure here is a row a user would act on."""
    predicted_same = [case for case in CASES if _bucket(case) == "same"]
    wrong = [case for case in predicted_same if case.expect != "same"]

    assert predicted_same, "nothing matched at all"
    precision = 1 - len(wrong) / len(predicted_same)

    assert precision >= MIN_PRECISION, "\n".join(
        [f"precision {precision:.0%}, floor {MIN_PRECISION:.0%}", "shown but wrong:"]
        + [f"  {case.id}: {case.listing.title} -- {case.why}" for case in wrong]
    )


def test_recall_on_genuine_matches() -> None:
    """Stops the precision gate being passed by rejecting everything."""
    genuine = [case for case in CASES if case.expect == "same"]
    missed = [case for case in genuine if _bucket(case) != "same"]

    recall = 1 - len(missed) / len(genuine)

    assert recall >= MIN_RECALL, "\n".join(
        [f"recall {recall:.0%}, floor {MIN_RECALL:.0%}", "the product, not shown:"]
        + [f"  {case.id}: {case.listing.title} -- {case.why}" for case in missed]
    )


def test_variants_are_filed_as_variants() -> None:
    """Not part of the precision gate -- a variant never reaches the price
    table -- but a 128GB phone filed as 'different' loses the user a genuinely
    useful comparison, and filed as 'same' is the error precision measures.
    """
    variants = [case for case in CASES if case.expect == "variant"]
    misfiled = [case for case in variants if _bucket(case) != "variant"]

    accuracy = 1 - len(misfiled) / len(variants)

    assert accuracy >= MIN_VARIANT_ACCURACY, "\n".join(
        [f"variant accuracy {accuracy:.0%}", "misfiled:"]
        + [f"  {case.id}: filed as {_bucket(case)} -- {case.why}" for case in misfiled]
    )


def test_no_accessory_ever_reaches_the_price_table() -> None:
    """Held absolutely rather than to a percentage.

    Every other error shows a plausible wrong price. This one shows a Rs 450
    screen protector as the cheapest iPhone in Nepal, and no aggregate floor
    should be able to absorb it.
    """
    accessories = [case for case in CASES if "Accessory." in case.why]
    assert accessories, "the fixture set lost its accessory cases"

    for case in accessories:
        assert _bucket(case) != "same", f"{case.id}: {case.listing.title}"


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_each_pair_individually(case: Case) -> None:
    """Reported per case so a regression names the pair it broke.

    Expected to fail for cases the fixtures mark as a KNOWN GAP; the gates
    above are what must hold.
    """
    if "KNOWN GAP" in case.why:
        pytest.xfail(case.why)

    assert _bucket(case) == case.expect, case.why
