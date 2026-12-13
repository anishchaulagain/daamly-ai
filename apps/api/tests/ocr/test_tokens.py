"""Seam: harvest_tokens().

What this catches: pulling the few high-signal fragments out of OCR output
that actually discriminate between products -- model numbers, capacities and
prices. Everything else on a quotation is noise for matching purposes.

What this misses: meaning. This finds that "VOS-3520-I5" looks like a model
number; it has no idea it is a Dell.
"""

from __future__ import annotations

import pytest
from bhau.ocr.tokens import harvest_tokens

# Devanagari digits are U+0966..U+096F. Nepali shop signage, handwritten
# quotations and printed price lists use them routinely.
DEVANAGARI_PRICE = "रु ५५,९९९"


class TestModelNumbers:
    def test_finds_a_hyphenated_model_number(self) -> None:
        tokens = harvest_tokens("Model: VOS-3520-I5")

        assert "VOS-3520-I5" in tokens.model_numbers

    def test_finds_a_model_number_without_separators(self) -> None:
        tokens = harvest_tokens("ASUS X1502ZA laptop")

        assert "X1502ZA" in tokens.model_numbers

    def test_ignores_registration_and_contact_numbers(self) -> None:
        """A PAN or mobile number has the same letters-then-digits shape as a
        model number. Feeding one to the search stage sends it hunting for a
        product that does not exist."""
        tokens = harvest_tokens("PAN 301234567 Contact 9841234567 Tel 01-4567890")

        assert tokens.model_numbers == []

    def test_ignores_plain_quantities(self) -> None:
        """'Qty: 1' and 'VAT 13%' are not model numbers, and treating them as
        such would send the search after nonsense."""
        tokens = harvest_tokens("Qty: 1    VAT 13%    Total 5")

        assert tokens.model_numbers == []


class TestCapacities:
    def test_normalizes_spacing_and_case(self) -> None:
        tokens = harvest_tokens("512 gb SSD and 16GB ram")

        assert "512GB" in tokens.capacities
        assert "16GB" in tokens.capacities

    def test_separates_memory_from_storage_when_labelled(self) -> None:
        """The single most common cause of a wrong match.

        '16GB RAM, 512GB SSD' and '512GB RAM' are not the same machine, and a
        comparison that conflates them prices the wrong product.
        """
        tokens = harvest_tokens("Intel i5, 16GB RAM, 512GB SSD")

        assert tokens.ram == "16GB"
        assert tokens.storage == "512GB"

    def test_leaves_role_unset_when_the_text_does_not_say(self) -> None:
        """Guessing which number is RAM would be worse than admitting we do
        not know -- a wrong variant is worse than an unknown one."""
        tokens = harvest_tokens("256GB")

        assert tokens.ram is None
        assert tokens.storage is None
        assert "256GB" in tokens.capacities


class TestPrices:
    def test_reads_a_plainly_grouped_price(self) -> None:
        tokens = harvest_tokens("Rate: NPR 55,999")

        assert 55_999 in tokens.prices_npr

    def test_reads_an_ungrouped_price(self) -> None:
        """Regression: the amount pattern used to try its grouped branch first
        with zero separators required, so 'NPR 55999' matched as '559' -- a
        55,999 rupee price silently read as 559."""
        tokens = harvest_tokens("Rate: NPR 55999")

        assert 55_999 in tokens.prices_npr

    def test_reads_lakh_grouping(self) -> None:
        """South Asian grouping puts the separator every two digits above the
        thousand. A parser written for Western grouping reads 1,29,999 as 129
        or fails outright."""
        tokens = harvest_tokens("Price Rs. 1,29,999 only")

        assert 129_999 in tokens.prices_npr

    def test_reads_the_devanagari_rupee_form(self) -> None:
        tokens = harvest_tokens(DEVANAGARI_PRICE)

        assert 55_999 in tokens.prices_npr

    def test_reads_the_trailing_slash_form(self) -> None:
        """'55999/-' is how prices are written on half the price tags in
        Kathmandu."""
        tokens = harvest_tokens("Offer 45000/- cash")

        assert 45_000 in tokens.prices_npr

    @pytest.mark.parametrize(
        "text",
        [
            "VAT 13%",
            "PAN 301234567",
            "Contact 9841234567",
            "Warranty 12 months",
        ],
    )
    def test_ignores_numbers_that_are_not_prices(self, text: str) -> None:
        """A PAN number or a mobile number read as a price would poison every
        statistic the comparison computes."""
        assert harvest_tokens(text).prices_npr == []

    def test_ignores_a_percentage_adjacent_to_a_currency_mark(self) -> None:
        tokens = harvest_tokens("Discount 13% on Rs. 20,000")

        assert tokens.prices_npr == [20_000]


class TestWholeQuotation:
    QUOTATION = """New Road Computer Center
Kathmandu, Nepal | PAN 301234567

Item: Dell Vostro 15 3520
Model: VOS-3520-I5
Spec: Intel i5, 16GB RAM, 512GB SSD
Qty: 1    Rate: NPR 55,999
VAT 13%: NPR 7,280
Total: NPR 63,279
Contact: 9841234567"""

    def test_reads_a_realistic_nepali_quotation(self) -> None:
        tokens = harvest_tokens(self.QUOTATION)

        assert "VOS-3520-I5" in tokens.model_numbers
        assert tokens.ram == "16GB"
        assert tokens.storage == "512GB"
        assert 55_999 in tokens.prices_npr
        assert 63_279 in tokens.prices_npr

    def test_does_not_mistake_the_pan_or_phone_number_for_a_price(self) -> None:
        tokens = harvest_tokens(self.QUOTATION)

        assert 301_234_567 not in tokens.prices_npr
        assert 9_841_234_567 not in tokens.prices_npr

    def test_does_not_mistake_the_pan_number_for_a_model_number(self) -> None:
        tokens = harvest_tokens(self.QUOTATION)

        assert not any("301234567" in m for m in tokens.model_numbers)
