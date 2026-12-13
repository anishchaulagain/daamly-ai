"""Seam: extract_pdf().

What this catches: the text-layer-versus-render decision. This is the biggest
cost and accuracy lever in the whole ingest stage. Most Nepali shop quotations
arrive as digital PDFs whose text is already embedded, where extraction is both
free and perfectly accurate. Rendering those to images and running OCR over
them would be slower and strictly worse.

What this misses: OCR quality itself, which belongs to Stage 2.
"""

from __future__ import annotations

from bhau.ingest.pdf import MAX_RENDERED_PAGES, extract_pdf

from .conftest import scanned_pdf, text_pdf


def test_digital_quotation_uses_its_embedded_text() -> None:
    result = extract_pdf(text_pdf())

    assert not result.needs_ocr
    assert "Dell Vostro 15 3520" in result.text


def test_pages_with_text_are_not_rendered() -> None:
    """Rendering is the expensive path. If the text is already there, we must
    not pay for images nobody will look at."""
    result = extract_pdf(text_pdf())

    assert all(page.image is None for page in result.pages)


def test_scanned_quotation_falls_through_to_ocr() -> None:
    """A photographed or scanned quotation has no text layer, so the only way
    to read it is to render the page and hand it to OCR."""
    result = extract_pdf(scanned_pdf())

    assert result.needs_ocr
    assert result.pages[0].image is not None


def test_scanner_watermark_alone_does_not_count_as_a_text_layer() -> None:
    """Scanner apps stamp a line of text onto otherwise image-only pages.

    Treating that stamp as a usable text layer would skip OCR and silently
    return a document containing nothing but the watermark.
    """
    result = extract_pdf(text_pdf("Scanned by CamScanner"))

    assert result.needs_ocr


def test_every_page_of_a_multipage_quotation_is_read() -> None:
    result = extract_pdf(text_pdf("Lenovo V15 IGL -- NPR 37,999 per unit", pages=3))

    assert len(result.pages) == 3
    assert result.text.count("Lenovo V15 IGL") == 3


def test_page_count_is_capped() -> None:
    """A long catalog must not be able to exhaust memory or burn the whole
    daily vision quota in a single upload."""
    result = extract_pdf(scanned_pdf(), max_pages=2)

    assert len(result.pages) <= 2


def test_default_page_cap_is_sane() -> None:
    assert 0 < MAX_RENDERED_PAGES <= 50
