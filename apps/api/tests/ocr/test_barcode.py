"""Seam: decode_barcodes().

What this catches: recovery of the single highest-value signal in the whole
pipeline. A readable EAN or UPC turns product matching from a fuzzy title
comparison into an exact identifier lookup, which removes essentially all
ambiguity about whether two listings are the same product.

What this misses: whether a decoded code corresponds to anything on sale in
Nepal. That is the search stage's problem.
"""

from __future__ import annotations

from bhau.ocr.barcode import decode_barcodes

from .conftest import SAMPLE_EAN_13, barcode_image, on_canvas, qr_image, to_png


def test_reads_an_ean13_from_a_photo(ean13_png: bytes) -> None:
    codes = decode_barcodes(ean13_png)

    assert [c.value for c in codes] == [SAMPLE_EAN_13]


def test_a_decoded_ean_is_marked_as_a_product_identifier(ean13_png: bytes) -> None:
    """Only this flag is allowed to short-circuit matching, so it has to be
    right about what kind of code it saw."""
    code = decode_barcodes(ean13_png)[0]

    assert code.is_product_code
    assert code.format.upper().startswith("EAN")


def test_an_image_without_a_barcode_yields_nothing(blank_png: bytes) -> None:
    """Most uploads have no barcode at all. That is an ordinary outcome, not
    an error -- the pipeline simply falls back to fuzzy matching."""
    assert decode_barcodes(blank_png) == []


def test_a_qr_code_is_not_treated_as_a_product_identifier() -> None:
    """QR codes on packaging are nearly always a marketing URL or a warranty
    registration page, not a product identifier.

    Short-circuiting the match on one would pin the entire price comparison to
    whatever that URL happened to be.
    """
    codes = decode_barcodes(to_png(on_canvas(qr_image())))

    assert codes, "the QR code should still be decoded"
    assert not any(c.is_product_code for c in codes)


def test_several_barcodes_in_one_image_are_all_returned() -> None:
    """Retail packaging routinely carries more than one -- a product EAN
    alongside a shipping or batch code."""
    first = barcode_image("590123412345")
    second = barcode_image("400638133393")

    canvas = on_canvas(first, canvas=(1000, 900), at=(40, 40))
    canvas.paste(second, (40, 460))

    values = {c.value for c in decode_barcodes(to_png(canvas))}

    assert len(values) == 2


def test_an_upside_down_barcode_is_still_read() -> None:
    """Photographs of shelves are not taken carefully."""
    rotated = on_canvas(barcode_image()).rotate(180, expand=True)

    assert [c.value for c in decode_barcodes(to_png(rotated))] == [SAMPLE_EAN_13]


def test_unreadable_bytes_yield_nothing_rather_than_raising() -> None:
    """A corrupt upload must not take down the stage. Ingest has already
    validated the file type; anything odd reaching here is degraded data, not
    a programming error."""
    assert decode_barcodes(b"this is not an image") == []
