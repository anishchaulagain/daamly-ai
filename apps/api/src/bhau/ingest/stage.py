"""Stage 0 — ingest.

Takes whatever the user uploaded and produces one consistent result the rest
of the pipeline can rely on: identified, normalized, and fingerprinted.

This stage performs no I/O of its own. It takes bytes and returns a value.
Object storage and the database are the caller's concern, which is what keeps
the whole stage testable offline in milliseconds with no containers running.
"""

from __future__ import annotations

from dataclasses import dataclass

from .detect import SourceType, detect_source_type
from .fingerprint import (
    NEAR_DUPLICATE_THRESHOLD,
    fingerprint,
    is_near_duplicate,
    perceptual_hash,
)
from .image import NormalizedImage, normalize_image
from .pdf import PdfExtraction, extract_pdf

__all__ = [
    "IngestResult",
    "SourceType",
    "UnsupportedUploadError",
    "ingest",
]


class UnsupportedUploadError(Exception):
    """The upload is not something this pipeline can read."""


@dataclass(frozen=True, slots=True)
class IngestResult:
    """Everything Stage 0 established about an upload."""

    source_type: SourceType
    sha256: str
    perceptual_hash: str | None
    """Set whenever we have an image to hash. ``None`` for text-layer PDFs,
    which have no visual representation to compare."""

    image: NormalizedImage | None = None
    pdf: PdfExtraction | None = None

    @property
    def needs_ocr(self) -> bool:
        """Whether Stage 2 has anything left to read.

        A plain image always does. A PDF only does when some page lacked a
        usable text layer.
        """
        if self.pdf is not None:
            return self.pdf.needs_ocr
        return self.source_type is SourceType.IMAGE

    @property
    def text(self) -> str:
        """Text recovered without OCR. Empty for images."""
        return self.pdf.text if self.pdf is not None else ""

    def is_duplicate_of(
        self, other: IngestResult, threshold: int = NEAR_DUPLICATE_THRESHOLD
    ) -> bool:
        """Whether two uploads are the same thing.

        Identical bytes settle it immediately. Otherwise we fall back to the
        perceptual hash, which is what catches the same photo re-uploaded after
        a messaging app recompressed it.
        """
        if self.sha256 == other.sha256:
            return True

        if self.perceptual_hash is None or other.perceptual_hash is None:
            return False

        return is_near_duplicate(self.perceptual_hash, other.perceptual_hash, threshold)


def ingest(data: bytes, filename: str | None = None) -> IngestResult:
    """Run Stage 0 over an uploaded file.

    ``filename`` is accepted for logging and provenance only. It never
    influences how the file is parsed -- see :mod:`bhau.ingest.detect`.

    Raises:
        UnsupportedUploadError: the content is empty or not a readable image or PDF.
    """
    source_type = detect_source_type(data)
    if source_type is None:
        raise UnsupportedUploadError(
            f"Upload is not a readable image or PDF (filename={filename!r}, {len(data)} bytes)"
        )

    sha256 = fingerprint(data).sha256

    if source_type is SourceType.IMAGE:
        image = normalize_image(data)
        return IngestResult(
            source_type=source_type,
            sha256=sha256,
            # Hash the normalized image, not the original. Two uploads of one
            # photo at different orientations or sizes must agree, and they
            # only do once both have been uprighted and bounded.
            perceptual_hash=perceptual_hash(image.data),
            image=image,
        )

    extraction = extract_pdf(data)
    first_render = next((page.image for page in extraction.pages if page.image is not None), None)

    return IngestResult(
        source_type=source_type,
        sha256=sha256,
        # Only scanned PDFs have pixels to compare. A digital quotation is
        # deduplicated by content hash alone.
        perceptual_hash=perceptual_hash(first_render) if first_render else None,
        pdf=extraction,
    )
