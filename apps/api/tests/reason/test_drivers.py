"""Seam: detect_drivers().

What this catches: whether the comparison can explain itself. A 20-40% spread
on one SKU is normal in Nepal and almost none of it is arbitrary -- the cheap
row is usually a grey import with no bill and no warranty. Showing the numbers
without that is worse than showing nothing, because the user reads the cheapest
row as the best deal and it very often is not.

What this misses: anything the seller did not write down. Absence proves
nothing here, so every driver is asserted and none is ever denied -- a listing
silent about warranty gets no warranty badge in either direction.
"""

from __future__ import annotations

import pytest
from bhau.reason.drivers import PriceDriver, detect_drivers
from bhau.search.listing import Condition, Listing


def listing(title: str, **overrides: object) -> Listing:
    base: dict[str, object] = {
        "url": "https://daraz.com.np/p/1",
        "title": title,
        "store": "daraz.com.np",
        "price_npr": 189_000,
    }
    base.update(overrides)
    return Listing(**base)  # type: ignore[arg-type]


def drivers(title: str, **overrides: object) -> set[PriceDriver]:
    return {found.driver for found in detect_drivers(listing(title, **overrides))}


class TestWarranty:
    """The largest driver for electronics, and the one a buyer most regrets
    discovering after the fact."""

    @pytest.mark.parametrize(
        "title",
        [
            "Apple iPhone 15 Pro 256GB - Official Warranty",
            "Apple iPhone 15 Pro 256GB (Brand Warranty)",
            "Apple iPhone 15 Pro with 1 year warranty",
            "Apple iPhone 15 Pro - Authorized Distributor Warranty",
            "Apple iPhone 15 Pro - Nepali Warranty",
        ],
    )
    def test_an_official_warranty_is_read(self, title: str) -> None:
        assert PriceDriver.OFFICIAL_WARRANTY in drivers(title)

    @pytest.mark.parametrize(
        "title",
        [
            "Apple iPhone 15 Pro 256GB - Grey Import",
            "Apple iPhone 15 Pro 256GB (HK Version)",
            "Apple iPhone 15 Pro - International Version",
            "Apple iPhone 15 Pro - Dubai Stock",
            "Apple iPhone 15 Pro - Imported Piece",
        ],
    )
    def test_grey_import_is_read(self, title: str) -> None:
        assert PriceDriver.GREY_IMPORT in drivers(title)

    def test_grey_import_and_no_warranty_are_both_recorded(self) -> None:
        """Listings state both routinely, and they are separate facts: one is
        where the stock came from, the other is what the buyer gets."""
        found = drivers("iPhone 15 Pro - HK Version, No Warranty")

        assert PriceDriver.GREY_IMPORT in found
        assert PriceDriver.NO_WARRANTY in found

    def test_an_official_claim_settles_the_question(self) -> None:
        """A listing claiming an official warranty and mentioning a grey
        import in the same breath is describing a bundled extra, not the
        product. Badging both would tell the user nothing."""
        found = drivers("iPhone 15 Pro Official Warranty (case is HK version)")

        assert PriceDriver.OFFICIAL_WARRANTY in found
        assert PriceDriver.GREY_IMPORT not in found

    def test_silence_asserts_nothing(self) -> None:
        """Most listings say nothing about warranty. Reading that as 'no
        warranty' would brand the majority of the market."""
        found = drivers("Apple iPhone 15 Pro 256GB Natural Titanium")

        assert PriceDriver.OFFICIAL_WARRANTY not in found
        assert PriceDriver.NO_WARRANTY not in found
        assert PriceDriver.GREY_IMPORT not in found

    def test_warranty_is_read_from_the_dedicated_field_too(self) -> None:
        found = drivers("Apple iPhone 15 Pro 256GB", warranty="1 Year Official Warranty")

        assert PriceDriver.OFFICIAL_WARRANTY in found


class TestBill:
    """13% of the gap between two otherwise identical prices, and the reason a
    business buyer cannot simply take the cheaper row."""

    @pytest.mark.parametrize(
        "title",
        [
            "Dell Vostro 3520 - VAT Bill Available",
            "Dell Vostro 3520 (with bill)",
            "Dell Vostro 3520 - Tax Invoice provided",
            "Dell Vostro 3520 - PAN bill",
        ],
    )
    def test_a_vat_bill_is_read(self, title: str) -> None:
        assert PriceDriver.VAT_BILL in drivers(title)

    @pytest.mark.parametrize(
        "title",
        [
            "Dell Vostro 3520 - No Bill",
            "Dell Vostro 3520 (without VAT bill)",
            "Dell Vostro 3520 - Bill: not available",
        ],
    )
    def test_no_bill_is_read(self, title: str) -> None:
        assert PriceDriver.NO_BILL in drivers(title)

    def test_a_bill_number_is_not_a_refusal_to_issue_a_bill(self) -> None:
        """Every PDF quotation this pipeline ingests carries a "Bill No.",
        and reading one as "no bill" inverts the fact entirely."""
        found = drivers("Dell Vostro 3520 - Bill No. 4471, VAT registered")

        assert PriceDriver.NO_BILL not in found

    def test_without_a_bill_is_not_read_as_with_one(self) -> None:
        """'without bill' contains 'with bill'. Getting this backwards puts a
        13% price difference on exactly the wrong row."""
        for title in ("Dell Vostro 3520 without bill", "Dell Vostro 3520 (without VAT bill)"):
            found = drivers(title)

            assert PriceDriver.NO_BILL in found, title
            assert PriceDriver.VAT_BILL not in found, title


class TestDelivery:
    def test_cash_on_delivery_is_read(self) -> None:
        assert PriceDriver.CASH_ON_DELIVERY in drivers("Samsung A54 - COD available")

    def test_inside_valley_only_is_read(self) -> None:
        """Not a discount. It is a listing that cannot serve most of the
        country, and ranking it first for a buyer in Pokhara is wrong."""
        assert PriceDriver.INSIDE_VALLEY_ONLY in drivers("Samsung A54 - Inside Valley only")

    def test_delivering_outside_the_valley_is_not_a_valley_restriction(self) -> None:
        """'Kathmandu valley and outside valley delivery available' mentions
        the valley and restricts nothing."""
        found = drivers("Samsung A54 - Kathmandu valley and outside valley delivery available")

        assert PriceDriver.INSIDE_VALLEY_ONLY not in found

    def test_free_delivery_is_read_from_the_shipping_field(self) -> None:
        assert PriceDriver.FREE_DELIVERY in drivers("Samsung A54", shipping_npr=0)

    def test_free_delivery_is_read_from_the_text(self) -> None:
        assert PriceDriver.FREE_DELIVERY in drivers("Samsung A54 - Free Home Delivery")


class TestCondition:
    def test_used_comes_from_the_listing_field(self) -> None:
        """Condition is settled by the search stage against the title; this
        stage reads its answer rather than guessing again."""
        assert PriceDriver.USED in drivers("Samsung A54", condition=Condition.USED)

    def test_refurbished_is_distinct_from_used(self) -> None:
        found = drivers("Samsung A54", condition=Condition.REFURBISHED)

        assert PriceDriver.REFURBISHED in found
        assert PriceDriver.USED not in found


class TestEvidence:
    def test_every_driver_quotes_the_words_that_asserted_it(self) -> None:
        """A badge saying 'Grey import' is a claim the user takes on trust.
        One quoting 'HK Version, No Warranty' is one they can check against
        the link."""
        found = detect_drivers(listing("iPhone 15 Pro 256GB - HK Version, No Warranty"))

        assert found
        for evidence in found:
            assert evidence.quote.strip(), f"{evidence.driver} asserted with no quote"

    def test_the_quote_contains_the_phrase_it_matched(self) -> None:
        found = detect_drivers(listing("iPhone 15 Pro - Official Warranty, VAT bill available"))
        quotes = {evidence.driver: evidence.quote.lower() for evidence in found}

        assert "official warranty" in quotes[PriceDriver.OFFICIAL_WARRANTY]
        assert "bill" in quotes[PriceDriver.VAT_BILL]

    def test_every_driver_has_a_label_for_the_ui(self) -> None:
        for driver in PriceDriver:
            assert driver.label and driver.label != driver.value


class TestDevanagari:
    """Nepali listings mix scripts inside one sentence. Matching only clean
    English would miss the Hamrobazaar and social half of the market."""

    def test_a_devanagari_warranty_claim_is_read(self) -> None:
        assert PriceDriver.OFFICIAL_WARRANTY in drivers("iPhone 15 Pro अधिकारिक वारेन्टी")

    def test_a_devanagari_no_bill_claim_is_read(self) -> None:
        assert PriceDriver.NO_BILL in drivers("iPhone 15 Pro - बिल छैन")
