"""PDF handling for the ingest stage.

The decision this module makes -- read the embedded text, or render the page
and send it to OCR -- is the biggest cost and accuracy lever in ingest.

Most Nepali shop quotations are produced by software and carry a real text
layer. Reading it is free, instant and exact. Rendering those pages to images
and running OCR over them would be slower and strictly less accurate. Only
genuinely scanned or photographed documents need that fallback.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

# Pages are rendered at this resolution when OCR is needed. 200 DPI is the
# usual floor for reliably recognising small print such as model numbers.
RENDER_DPI = 200

# Maximum pages read from one upload.
#
# A 400-page supplier catalog would otherwise exhaust memory and, worse, burn
# the entire daily vision quota on a single upload.
MAX_RENDERED_PAGES = 20

# Minimum extracted characters for a page to count as having a real text layer.
#
# Scanner apps stamp a line like "Scanned by CamScanner" onto image-only pages.
# Without a floor, that stamp reads as a text layer, OCR gets skipped, and the
# document comes back containing nothing but the watermark.
MIN_TEXT_CHARS_PER_PAGE = 32


@dataclass(frozen=True, slots=True, repr=False)
class PdfPage:
    """One page, either read or rendered."""

    number: int
    text: str
    image: bytes | None
    """PNG bytes, present only when this page must go to OCR."""

    @property
    def needs_ocr(self) -> bool:
        return len(self.text.strip()) < MIN_TEXT_CHARS_PER_PAGE

    def __repr__(self) -> str:
        # Summarise the render rather than printing it. The default dataclass
        # repr dumps the full PNG, which buries any failing assertion under
        # kilobytes of binary.
        image = f"<{len(self.image)} bytes>" if self.image is not None else "None"
        preview = self.text[:40] + ("..." if len(self.text) > 40 else "")
        return f"PdfPage(number={self.number}, text={preview!r}, image={image})"


@dataclass(frozen=True, slots=True)
class PdfExtraction:
    """Everything ingest could read from a PDF."""

    pages: tuple[PdfPage, ...]
    truncated: bool
    """True when the document had more pages than the cap allowed."""

    @property
    def needs_ocr(self) -> bool:
        """Whether any page still needs reading by OCR.

        Mixed documents are real -- a typed cover page followed by scanned
        annexes -- so this is per-page, not all-or-nothing.
        """
        return any(page.needs_ocr for page in self.pages)

    @property
    def text(self) -> str:
        return "\n".join(page.text for page in self.pages if page.text.strip())


def extract_pdf(pdf_data: bytes, max_pages: int = MAX_RENDERED_PAGES) -> PdfExtraction:
    """Read a PDF, rendering only the pages that OCR will actually need."""
    pages: list[PdfPage] = []

    with pymupdf.open(stream=pdf_data, filetype="pdf") as doc:
        truncated = doc.page_count > max_pages

        for index, page in enumerate(doc.pages(0, min(doc.page_count, max_pages))):
            text = page.get_text().strip()
            has_usable_text = len(text) >= MIN_TEXT_CHARS_PER_PAGE

            # Render only when there is nothing to read. This is the whole
            # point of the module.
            image = None if has_usable_text else page.get_pixmap(dpi=RENDER_DPI).tobytes("png")

            pages.append(PdfPage(number=index + 1, text=text, image=image))

    return PdfExtraction(pages=tuple(pages), truncated=truncated)
