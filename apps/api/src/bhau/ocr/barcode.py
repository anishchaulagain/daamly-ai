"""Barcode decoding.

A readable EAN or UPC is the highest-value signal in the entire pipeline. It
turns matching from a fuzzy comparison of listing titles into an exact
identifier lookup, which removes essentially all doubt about whether two
listings are the same product -- including the variant confusion (128GB versus
256GB under near-identical titles) that fuzzy matching handles worst.

Most uploads will not contain one. That is ordinary, not exceptional: nothing
here raises when an image has no barcode.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass

import zxingcpp
from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

# Retail product symbologies.
#
# Only these identify a *product*. Everything else zxing can read -- QR,
# DataMatrix, Code128 and friends -- carries URLs, batch numbers or internal
# logistics references on retail packaging. Treating one of those as a product
# identifier would pin an entire price comparison to, say, whatever marketing
# page the manufacturer printed on the box.
_PRODUCT_FORMATS = frozenset(
    {
        "EAN-13",
        "EAN-8",
        "UPC-A",
        "UPC-E",
        "EANX",
        "ITF",  # ITF-14, the shipping-carton form of a GTIN
    }
)


@dataclass(frozen=True, slots=True)
class Barcode:
    """One decoded symbol."""

    value: str
    format: str

    @property
    def is_product_code(self) -> bool:
        """Whether this identifies a product rather than carrying other data.

        Only a true result may short-circuit product matching.
        """
        return self.format.upper().replace("_", "-") in _PRODUCT_FORMATS


def decode_barcodes(image_data: bytes) -> list[Barcode]:
    """Decode every barcode visible in an image.

    Returns an empty list when there is nothing to read, when the image cannot
    be decoded, or when the bytes are not an image at all. Ingest has already
    validated the file type, so anything odd arriving here is degraded data
    rather than a programming error, and the pipeline should carry on with
    fuzzy matching instead of failing the scan.
    """
    try:
        with Image.open(io.BytesIO(image_data)) as img:
            results = zxingcpp.read_barcodes(img.convert("RGB"))
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.info("barcode decoding skipped, image unreadable: %s", exc)
        return []

    codes: list[Barcode] = []
    seen: set[tuple[str, str]] = set()

    for result in results:
        if not result.valid or not result.text:
            continue

        key = (result.text, str(result.format))
        if key in seen:
            # The same symbol can be reported more than once when a photo
            # shows it at several scales.
            continue

        seen.add(key)
        codes.append(Barcode(value=result.text, format=str(result.format)))

    return codes
