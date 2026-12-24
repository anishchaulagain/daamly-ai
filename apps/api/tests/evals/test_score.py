"""What the evals count as right."""

from __future__ import annotations

from bhau.evals.cases import Expected
from bhau.evals.score import (
    comparable,
    known_prices,
    said_unsure,
    score_identity,
    score_query,
    score_verdict,
    stated_prices,
)
from bhau.extract.query import ProductQuery, Variant
from bhau.match.match import Match, MatchOutcome, MatchVerdict
from bhau.reason.stats import PriceTable, build_price_table
from bhau.reason.verdict import Verdict, row_id
from bhau.search.listing import Listing
from bhau.vision.client import ProductIdentity


def identity(**overrides: object) -> ProductIdentity:
    values: dict[str, object] = {
        "brand": "Dell",
        "model_guess": "Vostro 15 3520",
        "product_type": "laptop",
        "confidence": 0.9,
    }
    values.update(overrides)
    return ProductIdentity.model_validate(values)


class TestNormalising:
    def test_case_spacing_and_punctuation_are_not_disagreements(self) -> None:
        assert comparable("VOS-3520 i5") == comparable("vos 3520-I5")

    def test_none_and_empty_are_the_same(self) -> None:
        assert comparable(None) == comparable("") == ""


class TestIdentify:
    def test_the_right_brand_and_model_pass(self) -> None:
        score = score_identity(
            identity(), Expected(brand="dell", model="Vostro 15 3520"), unsure=False
        )
        assert score.passed
        assert score.checks == {"brand": True, "model": True, "confident_wrong": True}

    def test_a_brand_repeated_in_the_model_name_is_not_a_mistake(self) -> None:
        score = score_identity(
            identity(model_guess="Dell Vostro 15 3520"),
            Expected(model="Vostro 15 3520"),
            unsure=False,
        )
        assert score.checks["model"]

    def test_a_confident_wrong_model_is_reported_as_such(self) -> None:
        score = score_identity(
            identity(model_guess="Inspiron 15 3520"), Expected(model="Vostro 15 3520"), unsure=False
        )
        assert not score.passed
        assert score.checks["confident_wrong"] is False
        assert any("confident" in line for line in score.detail)

    def test_a_hedged_wrong_model_fails_but_is_not_confidently_wrong(self) -> None:
        score = score_identity(
            identity(model_guess="Inspiron 15 3520", confidence=0.3),
            Expected(model="Vostro 15 3520"),
            unsure=False,
        )
        assert not score.passed
        assert score.checks["confident_wrong"] is True

    def test_fields_left_out_of_the_case_are_not_scored(self) -> None:
        score = score_identity(
            identity(model_guess="anything"), Expected(brand="Dell"), unsure=False
        )
        assert score.passed
        assert "model" not in score.checks

    def test_null_means_the_field_should_be_empty(self) -> None:
        expect = Expected.model_validate({"brand": "Dell", "model": None})
        assert not score_identity(identity(), expect, unsure=False).passed
        assert score_identity(identity(model_guess=None), expect, unsure=False).passed

    def test_an_unclear_photo_passes_only_if_the_model_hedges(self) -> None:
        assert score_identity(identity(confidence=0.3), Expected(), unsure=True).passed
        assert not score_identity(identity(confidence=0.9), Expected(), unsure=True).passed

    def test_naming_nothing_counts_as_unsure(self) -> None:
        assert said_unsure(identity(brand=None, model_guess=None, confidence=0.9))


class TestExtract:
    def test_scores_each_labelled_field_of_the_query(self) -> None:
        query = ProductQuery(
            brand="Dell",
            model="Vostro 15 3520",
            category="laptop",
            variant=Variant(storage="512GB", ram="8GB"),
        )
        score = score_query(
            query, Expected(brand="Dell", storage="512 GB", ram="16GB"), unsure=False
        )
        assert score.checks == {"brand": True, "storage": True, "ram": False}
        assert score.detail == ["ram: expected '16GB', got '8GB'"]

    def test_an_unclear_input_must_make_the_scan_ask_first(self) -> None:
        sure = ProductQuery(brand="Dell", model="Vostro", confidence={"brand": 0.9})
        unsure = ProductQuery(uncertain_fields=["model"])
        assert not score_query(sure, Expected(), unsure=True).passed
        assert score_query(unsure, Expected(), unsure=True).passed


def match(price: int, store: str) -> Match:
    listing = Listing(
        url=f"https://{store}/p/{price}",
        title="Dell Vostro 15 3520 Laptop",
        store=store,
        price_npr=price,
    )
    return Match(listing=listing, verdict=MatchVerdict.LIKELY, confidence=0.9)


def table() -> PriceTable:
    return build_price_table(
        MatchOutcome(
            comparable=[
                match(118_000, "smartdoko.com"),
                match(126_919, "neostore.com.np"),
                match(124_500, "itti.com.np"),
            ]
        )
    )


def verdict(text: str, cites: list[str] | None = None, **overrides: object) -> Verdict:
    built = table()
    values: dict[str, object] = {
        "recommendation": text,
        "cites": cites if cites is not None else [row_id(built.rows[0])],
    }
    values.update(overrides)
    return Verdict(**values)  # type: ignore[arg-type]


class TestVerdict:
    def test_a_grounded_answer_passes_every_rule(self) -> None:
        score = score_verdict(
            verdict("Buy the Smartdoko listing at Rs 1,18,000; it is Rs 8,919 cheaper."), table()
        )
        assert score.passed, score.detail

    def test_a_price_not_in_the_table_fails(self) -> None:
        score = score_verdict(verdict("Smartdoko sells it for Rs 115,000."), table())
        assert score.checks["prices_in_table"] is False
        assert "Rs 115,000" in score.detail[0]

    def test_a_field_name_in_the_prose_fails(self) -> None:
        score = score_verdict(verdict("The total_npr of the Smartdoko listing is lowest."), table())
        assert score.checks["no_field_names"] is False

    def test_a_listing_id_in_the_prose_fails(self) -> None:
        listing_id = row_id(table().rows[0])
        score = score_verdict(verdict(f"Buy {listing_id}."), table())
        assert score.checks["no_field_names"] is False

    def test_an_invented_citation_fails(self) -> None:
        score = score_verdict(
            verdict("Buy the Smartdoko one.", cites=[], dropped_citations=["daraz-ffff"]), table()
        )
        assert score.checks["citations_exist"] is False
        assert "daraz-ffff" in score.detail[0]

    def test_tiny_amounts_are_not_read_as_prices(self) -> None:
        assert stated_prices("about Rs 1.2 lakh, 15% more, Rs 85,999") == {85_999}

    def test_grouped_numbers_count_as_prices_without_a_currency_word(self) -> None:
        assert stated_prices("the 1,26,919 listing") == {126_919}

    def test_the_model_may_repeat_any_amount_it_was_given(self) -> None:
        known = known_prices(table())
        assert {118_000, 124_500, 126_919, 8_919, 6_500} <= known
        assert 0 not in known
