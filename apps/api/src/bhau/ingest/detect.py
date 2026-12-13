"""Source-type detection by content, not by filename.

Filenames lie. Users rename files, messaging apps rewrite extensions, and a
photo shared through several hands can arrive called ``quotation.pdf``.
Trusting the name would route that photo into the PDF parser and fail on a
perfectly valid upload, so every decision here is made from the bytes.
"""

from __future__ import annotations

from enum import StrEnum


class SourceType(StrEnum):
    """What kind of file an upload turned out to be."""

    IMAGE = "image"
    PDF = "pdf"


_PDF_MAGIC = b"%PDF-"

# Leading magic bytes, by format.
_IMAGE_MAGICS: tuple[bytes, ...] = (
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",  # JPEG
    b"GIF87a",
    b"GIF89a",
    b"BM",  # BMP
    b"II*\x00",  # TIFF, little-endian
    b"MM\x00*",  # TIFF, big-endian
)

# ISO base media formats identify themselves in an "ftyp" box at offset 4,
# followed by a brand. HEIC is the default iPhone camera format, so these
# arrive constantly from real users.
_ISO_BRANDS: frozenset[bytes] = frozenset(
    {
        b"heic",
        b"heix",
        b"heim",
        b"heis",
        b"hevc",
        b"hevm",
        b"hevs",
        b"mif1",
        b"msf1",
        b"avif",
        b"avis",
    }
)


def detect_source_type(data: bytes) -> SourceType | None:
    """Identify an upload from its leading bytes.

    Returns ``None`` when the content matches nothing we can process, which
    the caller turns into a rejection.
    """
    if not data:
        return None

    if data.startswith(_PDF_MAGIC):
        return SourceType.PDF

    if data.startswith(_IMAGE_MAGICS):
        return SourceType.IMAGE

    # RIFF container: WEBP identifies itself at offset 8.
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return SourceType.IMAGE

    # ISO base media (HEIC, AVIF): "ftyp" box at offset 4, brand at offset 8.
    if data[4:8] == b"ftyp" and data[8:12] in _ISO_BRANDS:
        return SourceType.IMAGE

    return None
