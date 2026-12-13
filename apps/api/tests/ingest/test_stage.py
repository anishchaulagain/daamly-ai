"""Seam: ingest().

What this catches: the wiring of the whole stage -- routing an upload to the
right handler, and producing one consistent result shape whatever came in.
Source-type detection is exercised here rather than tested directly, because
what matters is that a given upload lands in the right branch, not how the
sniffing works internally.

What this misses: fine-grained branch coverage inside each handler, which the
per-unit test modules cover.
"""

from __future__ import annotations

import pytest
from bhau.ingest.stage import SourceType, UnsupportedUploadError, ingest

from .conftest import checkerboard_image, gradient_image, scanned_pdf, text_pdf, to_jpeg, to_png


def test_photo_upload_is_normalized_and_fingerprinted() -> None:
    result = ingest(to_jpeg(gradient_image(size=(4000, 3000))))

    assert result.source_type is SourceType.IMAGE
    assert result.image is not None
    assert max(result.image.width, result.image.height) == 1536
    assert result.sha256
    assert result.perceptual_hash


def test_digital_quotation_skips_ocr_entirely() -> None:
    result = ingest(text_pdf())

    assert result.source_type is SourceType.PDF
    assert not result.needs_ocr
    assert "Dell Vostro 15 3520" in result.text


def test_scanned_quotation_is_routed_to_ocr() -> None:
    result = ingest(scanned_pdf())

    assert result.source_type is SourceType.PDF
    assert result.needs_ocr
    assert result.pdf is not None
    assert result.pdf.pages[0].image is not None


def test_file_type_comes_from_content_not_filename() -> None:
    """Users rename files, and messaging apps mangle extensions. Trusting the
    name would route a photo into the PDF parser and fail on a valid upload."""
    result = ingest(to_png(gradient_image()), filename="quotation.pdf")

    assert result.source_type is SourceType.IMAGE


def test_unsupported_file_is_rejected_clearly() -> None:
    with pytest.raises(UnsupportedUploadError):
        ingest(b"PK\x03\x04 this is a zip archive")


def test_empty_upload_is_rejected() -> None:
    with pytest.raises(UnsupportedUploadError):
        ingest(b"")


def test_the_same_photo_recompressed_fingerprints_as_a_duplicate() -> None:
    """The end-to-end quota defense: two different byte streams of one photo
    must be recognisable as the same upload."""
    photo = gradient_image()

    first = ingest(to_png(photo))
    second = ingest(to_jpeg(photo, quality=70))

    assert first.sha256 != second.sha256
    assert first.is_duplicate_of(second)


def test_different_products_are_not_duplicates() -> None:
    first = ingest(to_png(gradient_image()))
    second = ingest(to_png(checkerboard_image()))

    assert not first.is_duplicate_of(second)
