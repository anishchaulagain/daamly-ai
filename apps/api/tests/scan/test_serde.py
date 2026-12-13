"""Seam: stage payloads, to JSON and back.

What this catches: whether a stored scan can still be read by the code that
reads it next. These payloads outlive the process that wrote them -- a scan
stored this morning is read this afternoon by a redeployed worker -- and the
whole value of persisting them is that reading one back is cheaper than
redoing the work.

Two failures matter, in opposite directions. Losing a field means the reused
stage is subtly wrong, searching for a product slightly unlike the one that
was photographed. Being too strict means a payload is rejected and a request
is spent redoing work that was already paid for.

So the rule is: round-trip everything that changes an answer, and degrade
rather than raise on anything that does not -- except where degrading would
produce a confident wrong answer, which is where it raises.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from bhau.extract.query import Identifiers, ProductQuery, Variant
from bhau.ocr.text import OcrResult, TextLine
from bhau.reason.verdict import Verdict
from bhau.scan import serde
from bhau.search.listing import Channel, Condition, Listing
from bhau.vision.client import ProductIdentity


class TestProductQuery:
    def test_a_full_query_survives_the_round_trip(self) -> None:
        """Every field here changes what gets searched for, so every field
        has to come back."""
        original = ProductQuery(
            brand="Dell",
            model="Vostro 15 3520",
            category="laptop",
            condition="new",
            variant=Variant(storage="512GB", ram="16GB", color="black", size="15.6"),
            identifiers=Identifiers(ean="5901234123457", upc="012345678905", mpn="VOS-3520"),
            keywords=["laptop", "i5"],
            confidence={"model": 0.95, "brand": 0.8},
            uncertain_fields=["color"],
            observed_prices_npr=[126_919],
        )

        restored = serde.query_from_payload(serde.query_to_payload(original))

        assert restored == original

    def test_an_empty_query_survives_too(self) -> None:
        original = ProductQuery()

        assert serde.query_from_payload(serde.query_to_payload(original)) == original

    def test_a_malformed_payload_raises_rather_than_half_building(self) -> None:
        """A half-built query searches for the wrong product, which costs a
        request and returns prices for something else."""
        with pytest.raises(serde.PayloadError):
            serde.query_from_payload({"brand": "Dell", "variant": "not a dict"})

    def test_an_unknown_key_is_ignored(self) -> None:
        """So a payload written by a newer build is still readable by an
        older one, instead of failing the scan that reads it."""
        payload = serde.query_to_payload(ProductQuery(brand="Dell"))
        payload["something_added_later"] = {"nested": True}

        assert serde.query_from_payload(payload).brand == "Dell"


class TestListings:
    def test_a_listing_survives_the_round_trip(self) -> None:
        original = Listing(
            url="https://neostore.com.np/p/1",
            title="Dell Vostro 15 3520",
            store="neostore.com.np",
            price_npr=126_919,
            ean="5901234123457",
            condition=Condition.USED,
            channel=Channel.SOCIAL,
            seller="Kathmandu Electronics",
            shipping_npr=0,
            in_stock=True,
            warranty="1 year official",
            observed_at=datetime(2026, 12, 13, 9, 30, tzinfo=UTC),
        )

        restored = serde.listing_from_payload(serde.listing_to_payload(original))

        assert restored == original

    def test_a_listing_with_no_price_keeps_having_no_price(self) -> None:
        """'Price inbox' must not become a zero. A fabricated number in a
        comparison is the failure the whole listing model is built to
        prevent."""
        original = Listing(url="https://a/1", title="iPhone", store="a", price_npr=None)

        restored = serde.listing_from_payload(serde.listing_to_payload(original))

        assert restored.price_npr is None
        assert not restored.price_disclosed

    def test_unknown_shipping_does_not_become_free(self) -> None:
        original = Listing(url="https://a/1", title="iPhone", store="a", shipping_npr=None)

        restored = serde.listing_from_payload(serde.listing_to_payload(original))

        assert restored.shipping_npr is None
        assert not restored.shipping_known

    def test_a_listing_with_no_url_raises(self) -> None:
        """Linking out to the seller is the one thing every row must do."""
        with pytest.raises(serde.PayloadError):
            serde.listing_from_payload({"title": "Dell Vostro"})

    def test_an_unrecognised_channel_degrades_rather_than_failing(self) -> None:
        """A channel added after the row was written should cost that row its
        label, not cost the scan its listings."""
        payload = serde.listing_to_payload(Listing(url="https://a/1", title="t", store="a"))
        payload["channel"] = "a_channel_from_the_future"

        assert serde.listing_from_payload(payload).channel is Channel.RETAIL

    def test_a_list_of_listings_survives(self) -> None:
        originals = [
            Listing(url="https://a/1", title="One", store="a", price_npr=100),
            Listing(url="https://a/2", title="Two", store="a", price_npr=200),
        ]

        restored = serde.listings_from_payload(serde.listings_to_payload(originals))

        assert [listing.url for listing in restored] == ["https://a/1", "https://a/2"]

    def test_a_payload_with_no_listings_key_raises(self) -> None:
        with pytest.raises(serde.PayloadError):
            serde.listings_from_payload({"results": []})


class TestVisionIdentity:
    def test_an_identity_survives_the_round_trip(self) -> None:
        original = ProductIdentity(
            brand="Dell",
            product_type="laptop",
            model_guess="Vostro 15 3520",
            color="black",
            visible_logos=["Dell", "Intel"],
            condition="new",
            distinguishing_features=["numeric keypad"],
            confidence=0.86,
            model_used="nvidia/nemotron-3.5-super-vl:free",
        )

        restored = serde.identity_from_payload(serde.identity_to_payload(original))

        assert restored == original

    def test_a_payload_of_the_wrong_shape_raises(self) -> None:
        """Every field of ProductIdentity has a default, so pydantic accepts
        any dict and hands back an *empty* identity. Reusing that would send
        the search after nothing in particular -- worse than spending the
        request again."""
        with pytest.raises(serde.PayloadError):
            serde.identity_from_payload({"totally": "unrelated"})

    def test_a_genuinely_empty_identity_is_still_readable(self) -> None:
        """The vision stage stores one of these for a text-layer PDF, and it
        has to read back rather than forcing a pointless call."""
        payload = serde.identity_to_payload(ProductIdentity())

        assert serde.identity_from_payload(payload) == ProductIdentity()


class TestOcr:
    def test_recognised_lines_survive(self) -> None:
        original = OcrResult(
            lines=(
                TextLine(text="Dell Vostro 15 3520", confidence=0.97, top=10, left=20),
                TextLine(text="Rs 1,26,919", confidence=0.88, top=40, left=20),
            ),
            discarded_lines=3,
            text="Dell Vostro 15 3520 Rs 1,26,919",
        )

        restored = serde.ocr_from_payload(serde.ocr_to_payload(original))

        assert restored == original

    def test_the_discarded_count_survives(self) -> None:
        """A mostly-unreadable page has to stay visible as one, rather than
        reading back as a confident fragment."""
        original = OcrResult(lines=(), discarded_lines=11, text="")

        assert serde.ocr_from_payload(serde.ocr_to_payload(original)).discarded_lines == 11

    def test_a_missing_lines_key_reads_as_no_lines(self) -> None:
        assert serde.ocr_from_payload({"text": "something"}).is_empty


class TestVerdict:
    def test_a_verdict_survives_the_round_trip(self) -> None:
        original = Verdict(
            recommendation="Buy from NeoStore.",
            spread_explanation="The cheaper one is a grey import.",
            caveats=["Confirm the warranty is Nepali."],
            cites=["1", "2"],
            model_used="fake:free",
            dropped_citations=["daraz-999"],
        )

        assert serde.verdict_from_payload(serde.verdict_to_payload(original)) == original

    def test_dropped_citations_survive(self) -> None:
        """A model that invented a listing is a fact about that model, and the
        admin view needs it. Losing it on the round trip hides a bad model
        behind a cached verdict."""
        original = Verdict(recommendation="x", cites=["1"], dropped_citations=["made-up"])

        restored = serde.verdict_from_payload(serde.verdict_to_payload(original))

        assert restored.dropped_citations == ["made-up"]
        assert not restored.is_grounded
