"""Seam: match_listing().

What this catches: whether two things are the same product. Everything before
this stage produces *candidates*; this is what decides which of them a user is
actually shown a price for.

The failure mode that matters is not missing a listing -- it is confidently
including the wrong one. A comparison that quotes a charger as the cheapest
laptop, or a 128GB phone against a 256GB query, is worse than one that admits
it found less. Every judgement here is biased accordingly.

What this misses: semantic similarity. Two listings describing one product in
entirely different words will not match here; that needs embeddings, which
are a later signal.
"""

from __future__ import annotations

import pytest
from bhau.extract.query import Identifiers, ProductQuery, Variant
from bhau.match.match import MatchVerdict, match_all, match_listing
from bhau.search.listing import Condition, Listing


def query(**overrides: object) -> ProductQuery:
    base: dict[str, object] = {
        "brand": "Dell",
        "model": "Vostro 15 3520",
        "category": "laptop",
    }
    base.update(overrides)
    return ProductQuery(**base)  # type: ignore[arg-type]


def listing(title: str, **overrides: object) -> Listing:
    base: dict[str, object] = {
        "url": "https://neostore.com.np/p/1",
        "title": title,
        "store": "neostore.com.np",
        "price_npr": 126_919,
    }
    base.update(overrides)
    return Listing(**base)  # type: ignore[arg-type]


class TestIdentifiers:
    def test_a_matching_ean_is_decisive(self) -> None:
        """The only signal here that cannot be wrong."""
        result = match_listing(
            query(identifiers=Identifiers(ean="5901234123457")),
            listing("Some Title That Looks Nothing Alike", ean="5901234123457"),
        )

        assert result.verdict is MatchVerdict.EXACT
        assert result.confidence == 1.0

    def test_a_differing_ean_rejects_outright(self) -> None:
        """Two different identifiers mean two different products, however
        similar the titles. Titles are suggestive; identifiers are not."""
        result = match_listing(
            query(identifiers=Identifiers(ean="5901234123457")),
            listing("Dell Vostro 15 3520", ean="4006381333931"),
        )

        assert result.verdict is MatchVerdict.REJECTED

    def test_a_upc_matches_the_same_code_written_as_an_ean(self) -> None:
        """A UPC-A is an EAN-13 with a leading zero.

        A barcode read off an imported box and a store's published EAN name
        one product at two widths. Compared as strings they disagree -- and
        a disagreement here rejects outright, so getting this wrong discards
        the correct listing with maximum confidence.
        """
        result = match_listing(
            query(identifiers=Identifiers(upc="012345678905")),
            listing("Dell Vostro 15 3520", ean="0012345678905"),
        )

        assert result.verdict is MatchVerdict.EXACT

    def test_an_absent_identifier_falls_through_to_the_other_signals(self) -> None:
        """Most Nepali listings carry no identifier at all. Requiring one
        would reject the entire market."""
        result = match_listing(
            query(identifiers=Identifiers(ean="5901234123457")),
            listing("Dell Vostro 15 3520 Laptop"),
        )

        assert result.verdict is not MatchVerdict.REJECTED


class TestPartNumbers:
    """The identifier Nepali stores actually publish.

    None of them expose an EAN field, but they do write the part number into
    the product name -- "HP 15s-fq5111TU" -- and it names one machine in one
    configuration.
    """

    def test_a_part_number_in_the_title_is_decisive(self) -> None:
        result = match_listing(
            query(brand="HP", model="15s laptop", identifiers=Identifiers(mpn="15s-fq5111TU")),
            listing("HP 15s-fq5111TU Core i3 Laptop"),
        )

        assert result.verdict is MatchVerdict.EXACT
        assert any("15s-fq5111TU" in reason for reason in result.reasons)

    def test_a_part_number_does_not_rescue_an_accessory(self) -> None:
        """'Charger for HP 15s-fq5111TU' states the number too, and is a
        charger. The accessory guard runs first for exactly this reason."""
        result = match_listing(
            query(brand="HP", model="15s laptop", identifiers=Identifiers(mpn="15s-fq5111TU")),
            listing("Charger for HP 15s-fq5111TU", price_npr=2_000),
        )

        assert result.verdict is MatchVerdict.REJECTED

    def test_a_part_number_does_not_match_a_longer_one(self) -> None:
        """FQ5111 inside FQ51110 is a different machine."""
        result = match_listing(
            query(brand="HP", model="15s laptop", identifiers=Identifiers(mpn="15s-fq5111")),
            listing("HP 15s-fq51110 Laptop"),
        )

        assert result.verdict is not MatchVerdict.EXACT


class TestAccessories:
    """The costliest failure this stage can make.

    A charger for a Dell Vostro 3520 contains every word of the query and
    costs Rs 2,000. Admitted to the comparison, it becomes the cheapest
    'Dell Vostro 3520' on the page -- telling a user they can buy a laptop for
    two thousand rupees.
    """

    @pytest.mark.parametrize(
        "title",
        [
            "Dell Vostro 15 3520 Charger 65W",
            "Laptop Bag for Dell Vostro 15 3520",
            "Dell Vostro 3520 Screen Protector",
            "Keyboard Cover for Dell Vostro 15 3520",
            "Dell Vostro 15 3520 Battery Replacement",
            "Dell Vostro 3520 Hard Case Cover",
            "Dell Vostro 15 3520 Power Adapter Cable",
        ],
    )
    def test_accessories_are_rejected(self, title: str) -> None:
        result = match_listing(query(), listing(title, price_npr=2_000))

        assert result.verdict is MatchVerdict.REJECTED
        assert any("accessor" in reason.lower() for reason in result.reasons)

    def test_the_product_itself_is_not_mistaken_for_an_accessory(self) -> None:
        result = match_listing(query(), listing("Dell Vostro 15 3520 Laptop"))

        assert result.verdict is not MatchVerdict.REJECTED

    def test_an_accessory_search_still_finds_accessories(self) -> None:
        """Someone photographing a charger should be shown chargers."""
        result = match_listing(
            query(model="Dell 65W Adapter", category="charger"),
            listing("Dell 65W Laptop Charger Adapter"),
        )

        assert result.verdict is not MatchVerdict.REJECTED


class TestVariants:
    def test_a_conflicting_storage_size_is_a_variant_not_a_match(self) -> None:
        """The plan's central correctness rule.

        A 128GB listing priced against a 256GB query is not a cheaper version
        of the same thing -- it is a different product. Showing it as the best
        price is the specific failure this bucket exists to prevent.
        """
        result = match_listing(
            query(variant=Variant(storage="256GB")),
            listing("Dell Vostro 15 3520 128GB SSD"),
        )

        assert result.verdict is MatchVerdict.VARIANT
        assert any("256GB" in reason and "128GB" in reason for reason in result.reasons)

    def test_a_conflicting_memory_size_is_a_variant(self) -> None:
        result = match_listing(
            query(variant=Variant(ram="16GB")),
            listing("Dell Vostro 15 3520 8GB RAM 512GB SSD"),
        )

        assert result.verdict is MatchVerdict.VARIANT

    def test_a_matching_variant_strengthens_the_match(self) -> None:
        result = match_listing(
            query(variant=Variant(storage="512GB", ram="16GB")),
            listing("Dell Vostro 15 3520 16GB RAM 512GB SSD"),
        )

        assert result.verdict is MatchVerdict.LIKELY
        assert result.confidence > 0.8

    def test_a_listing_that_states_no_variant_is_not_a_conflict(self) -> None:
        """Unknown is not different.

        Plenty of listings omit the configuration. Treating silence as a
        mismatch would discard most of the market.
        """
        result = match_listing(
            query(variant=Variant(storage="256GB")),
            listing("Dell Vostro 15 3520"),
        )

        assert result.verdict is not MatchVerdict.VARIANT


class TestBrandAndModel:
    def test_a_different_brand_rejects(self) -> None:
        result = match_listing(query(), listing("HP Pavilion 15 3520"))

        assert result.verdict is MatchVerdict.REJECTED

    def test_a_model_number_in_the_title_carries_the_match(self) -> None:
        result = match_listing(
            query(model="VOS-3520-I5"),
            listing("Dell Laptop VOS-3520-I5 Intel Core i5"),
        )

        assert result.verdict is MatchVerdict.LIKELY

    def test_a_dropped_screen_size_still_matches(self) -> None:
        """Stores write 'Vostro 3520' for the machine Dell calls
        'Vostro 15 3520'. Requiring every number would reject the market."""
        result = match_listing(query(), listing("Dell Vostro 3520 Laptop"))

        assert result.verdict is MatchVerdict.LIKELY

    def test_an_unrelated_product_rejects(self) -> None:
        result = match_listing(query(), listing("Samsung Galaxy A54 128GB"))

        assert result.verdict is MatchVerdict.REJECTED

    def test_a_different_model_from_the_same_brand_rejects(self) -> None:
        """Dell sells a Vostro 3520 and an Inspiron 3520. Sharing a brand and
        a number does not make them one product."""
        result = match_listing(query(), listing("Dell Inspiron 15 3520 Laptop"))

        assert result.verdict is MatchVerdict.REJECTED
        assert any("vostro" in reason.lower() for reason in result.reasons)


class TestReasons:
    def test_every_verdict_explains_itself(self) -> None:
        """The UI shows 'why this matched'. A confidence score with no reason
        is something a user has to take on trust, which is exactly what this
        stage has not earned yet."""
        for candidate in (
            listing("Dell Vostro 15 3520 Laptop"),
            listing("Dell Vostro 15 3520 Charger"),
            listing("Samsung Galaxy A54"),
        ):
            result = match_listing(query(), candidate)

            assert result.reasons, f"no reason given for {candidate.title!r}"

    def test_reasons_name_the_evidence_not_the_score(self) -> None:
        result = match_listing(
            query(identifiers=Identifiers(ean="5901234123457")),
            listing("Anything", ean="5901234123457"),
        )

        assert any("ean" in reason.lower() for reason in result.reasons)


class TestBucketing:
    def test_only_confident_matches_reach_the_price_table(self) -> None:
        candidates = [
            listing("Dell Vostro 15 3520 Laptop", url="https://a/1"),
            listing("Dell Vostro 15 3520 Charger", url="https://a/2", price_npr=2_000),
            listing("Dell Vostro 15 3520 128GB", url="https://a/3", price_npr=99_000),
            listing("Samsung Galaxy A54", url="https://a/4", price_npr=45_000),
        ]

        outcome = match_all(query(variant=Variant(storage="256GB")), candidates)

        assert [m.listing.url for m in outcome.comparable] == ["https://a/1"]

    def test_variants_are_kept_but_separated(self) -> None:
        """They are genuinely useful -- 'the 128GB is Rs 27,000 less' is worth
        knowing -- but they are a different product and cannot set the
        headline price."""
        candidates = [listing("Dell Vostro 15 3520 128GB", price_npr=99_000)]

        outcome = match_all(query(variant=Variant(storage="256GB")), candidates)

        assert outcome.comparable == []
        assert len(outcome.variants) == 1

    def test_rejected_listings_are_counted_not_silently_dropped(self) -> None:
        """A scan that found forty listings and showed one should be able to
        say why."""
        candidates = [
            listing("Dell Vostro 15 3520 Laptop", url="https://a/1"),
            listing("Samsung Galaxy A54", url="https://a/2"),
            listing("Dell Vostro 3520 Charger", url="https://a/3"),
        ]

        outcome = match_all(query(), candidates)

        assert outcome.rejected_count == 2

    def test_results_are_ordered_by_confidence(self) -> None:
        candidates = [
            listing("Dell Vostro laptop", url="https://a/1"),
            listing("Dell Vostro 15 3520 Laptop", url="https://a/2"),
        ]

        outcome = match_all(query(), candidates)

        confidences = [m.confidence for m in outcome.comparable]
        assert confidences == sorted(confidences, reverse=True)

    def test_an_empty_candidate_list_is_not_an_error(self) -> None:
        outcome = match_all(query(), [])

        assert outcome.comparable == []
        assert outcome.rejected_count == 0


class TestCondition:
    def test_a_used_listing_still_matches_but_says_so(self) -> None:
        """Hamrobazaar carries new and used side by side. A used unit is the
        same product at a different price, which is information the
        comparison needs rather than grounds for exclusion.
        """
        result = match_listing(
            query(), listing("Dell Vostro 15 3520 (Used)", condition=Condition.USED)
        )

        assert result.verdict is not MatchVerdict.REJECTED
        assert any("used" in reason.lower() for reason in result.reasons)
