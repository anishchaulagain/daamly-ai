"""Seam: fuse().

What this catches: how three sources that disagree get reconciled into one
query. Vision guesses, OCR reads, and a barcode knows -- and the order of
precedence between them decides whether the price search goes after the right
product.

What this misses: whether the resulting product exists or is on sale in Nepal.
That is the search stage's problem.
"""

from __future__ import annotations

from bhau.extract.fuse import fuse
from bhau.ocr.barcode import Barcode
from bhau.ocr.tokens import HarvestedTokens
from bhau.vision.client import ProductIdentity

EAN = Barcode(value="5901234123457", format="EAN-13")
QR = Barcode(value="https://example.com.np/promo", format="QRCode")


def identity(**overrides: object) -> ProductIdentity:
    base: dict[str, object] = {
        "brand": "Dell",
        "product_type": "laptop",
        "model_guess": "Vostro 15 3520",
        "color": "black",
        "confidence": 0.9,
    }
    base.update(overrides)
    return ProductIdentity(**base)  # type: ignore[arg-type]


class TestIdentifiers:
    def test_a_product_barcode_becomes_the_ean(self) -> None:
        query = fuse(identity(), barcodes=[EAN])

        assert query.identifiers.ean == "5901234123457"

    def test_a_qr_code_never_becomes_an_identifier(self) -> None:
        """A marketing URL as the product identifier would pin the entire
        comparison to whatever the manufacturer printed on the box."""
        query = fuse(identity(), barcodes=[QR])

        assert query.identifiers.ean is None
        assert query.identifiers.upc is None

    def test_an_ean_makes_the_query_certain(self) -> None:
        """An identifier is the one thing in this pipeline that is not a
        guess, so nothing should be sent back to the user for confirmation."""
        query = fuse(identity(brand=None, model_guess=None), barcodes=[EAN])

        assert not query.needs_confirmation


class TestModelNumber:
    def test_ocr_is_preferred_over_the_vision_guess(self) -> None:
        """OCR reads the characters printed on the label. The vision model
        infers from appearance and will happily produce a plausible model
        number that was never on the product.

        A wrong model number is the worst single failure in the pipeline: it
        sends the search confidently after a different product.
        """
        tokens = HarvestedTokens(model_numbers=["VOS-3520-I5"])

        query = fuse(identity(model_guess="Vostro 3520"), tokens=tokens)

        assert query.model == "VOS-3520-I5"

    def test_disagreement_is_surfaced_rather_than_hidden(self) -> None:
        tokens = HarvestedTokens(model_numbers=["VOS-3520-I5"])

        query = fuse(identity(model_guess="Inspiron 15"), tokens=tokens)

        assert query.needs_confirmation
        assert "model" in query.uncertain_fields

    def test_agreement_raises_confidence(self) -> None:
        tokens = HarvestedTokens(model_numbers=["VOS-3520-I5"])

        query = fuse(identity(model_guess="VOS-3520-I5"), tokens=tokens)

        assert not query.needs_confirmation
        assert query.confidence["model"] > 0.9

    def test_a_sku_and_its_marketing_name_are_treated_as_agreeing(self) -> None:
        """'VOS-3520-I5' is the SKU printed on the label; 'Vostro 15 3520' is
        what the machine is called. They are the same laptop.

        Flagging this as a conflict would send every correctly-identified Dell
        back to the user for confirmation.
        """
        tokens = HarvestedTokens(model_numbers=["VOS-3520-I5"])

        query = fuse(identity(model_guess="Vostro 15 3520"), tokens=tokens)

        assert "model" not in query.uncertain_fields

    def test_a_shared_number_across_product_lines_is_not_agreement(self) -> None:
        """Dell ships a Vostro 3520 and an Inspiron 3520. The number alone
        proves nothing -- these are different machines at different prices."""
        tokens = HarvestedTokens(model_numbers=["VOS-3520-I5"])

        query = fuse(identity(model_guess="Inspiron 3520"), tokens=tokens)

        assert "model" in query.uncertain_fields

    def test_the_vision_guess_is_used_when_ocr_found_nothing(self) -> None:
        query = fuse(identity(model_guess="Vostro 15 3520"), tokens=HarvestedTokens())

        assert query.model == "Vostro 15 3520"


class TestVariant:
    def test_memory_and_storage_come_from_ocr(self) -> None:
        """Vision models cannot see how much RAM a laptop has. OCR can read it
        off the spec sticker."""
        tokens = HarvestedTokens(ram="16GB", storage="512GB")

        query = fuse(identity(), tokens=tokens)

        assert query.variant.ram == "16GB"
        assert query.variant.storage == "512GB"

    def test_colour_comes_from_vision(self) -> None:
        query = fuse(identity(color="space grey"))

        assert query.variant.color == "space grey"

    def test_an_unlabelled_capacity_is_not_assigned_a_role(self) -> None:
        """Guessing that a lone '256GB' is storage would produce a confident
        variant mismatch, which is worse than an unknown variant."""
        tokens = HarvestedTokens(capacities=["256GB"])

        query = fuse(identity(), tokens=tokens)

        assert query.variant.ram is None
        assert query.variant.storage is None


class TestConfirmation:
    def test_a_missing_brand_is_flagged(self) -> None:
        query = fuse(identity(brand=None))

        assert query.needs_confirmation
        assert "brand" in query.uncertain_fields

    def test_low_vision_confidence_is_flagged(self) -> None:
        """A blurry photo produces a confident-sounding answer with a low
        score attached. Searching on it wastes the daily quota."""
        query = fuse(identity(confidence=0.2))

        assert query.needs_confirmation

    def test_a_clean_identification_needs_no_confirmation(self) -> None:
        query = fuse(
            identity(confidence=0.95),
            tokens=HarvestedTokens(model_numbers=["VOS-3520-I5"], ram="16GB"),
        )

        assert not query.needs_confirmation

    def test_nothing_recognised_at_all_is_flagged_not_searched(self) -> None:
        """Searching on an empty query returns noise and spends real requests
        doing it."""
        query = fuse(ProductIdentity())

        assert query.needs_confirmation
        assert query.is_empty


class TestKeywords:
    def test_distinguishing_features_become_keywords(self) -> None:
        query = fuse(identity(distinguishing_features=["numeric keypad", "15 inch display"]))

        assert "numeric keypad" in query.keywords

    def test_keywords_are_deduplicated_against_the_brand_and_model(self) -> None:
        """Repeating the brand in the keyword list skews later relevance
        scoring toward terms already carried by the query itself."""
        query = fuse(identity(brand="Dell", visible_logos=["Dell", "Intel"]))

        assert query.keywords.count("Dell") == 0
        assert "Intel" in query.keywords
