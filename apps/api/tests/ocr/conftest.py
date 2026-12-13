"""Fixtures for the OCR stage.

Barcodes are generated, not committed. The same reasoning as the ingest
fixtures: no opaque binaries in the repository, and nothing to download.
"""

from __future__ import annotations

import io

import barcode
import numpy as np
import pytest
import zxingcpp
from barcode.writer import ImageWriter
from PIL import Image

# A real, checksum-valid EAN-13. The first 12 digits are the payload; the
# library computes the 13th check digit, so the result is a barcode a scanner
# in a Kathmandu shop would actually accept.
SAMPLE_EAN_PAYLOAD = "590123412345"
SAMPLE_EAN_13 = "5901234123457"


def barcode_image(payload: str = SAMPLE_EAN_PAYLOAD, symbology: str = "ean13") -> Image.Image:
    """Render a barcode as an image."""
    code = barcode.get(symbology, payload, writer=ImageWriter())
    buf = io.BytesIO()
    code.write(buf, options={"module_height": 15.0, "quiet_zone": 6.5})
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def qr_image(text: str = "https://example.com.np/promo", scale: int = 8) -> Image.Image:
    """Render a QR code.

    Built with zxing-cpp's own writer rather than a separate QR library, to
    avoid a dependency that exists only to generate one fixture. The result is
    upscaled because a 33x33 module grid is too small to decode reliably once
    pasted onto a larger canvas.
    """
    symbol = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    array = np.asarray(zxingcpp.write_barcode_to_image(symbol))
    img = Image.fromarray(array).convert("RGB")
    return img.resize((img.width * scale, img.height * scale), Image.Resampling.NEAREST)


def blank_image(size: tuple[int, int] = (400, 300)) -> Image.Image:
    """An image with texture but no barcode.

    Not a flat fill: a decoder returning nothing from pure white proves less
    than one returning nothing from something that has edges to misread.
    """
    width, height = size
    ramp = np.linspace(40, 220, width, dtype=np.uint8)
    plane = np.tile(ramp, (height, 1))
    return Image.fromarray(np.dstack([plane, plane, plane]))


def on_canvas(
    img: Image.Image, canvas: tuple[int, int] = (900, 700), at: tuple[int, int] = (60, 80)
) -> Image.Image:
    """Paste an image onto a larger white background.

    Closer to a real photograph, where the barcode occupies part of a frame
    rather than filling it edge to edge.
    """
    background = Image.new("RGB", canvas, (255, 255, 255))
    background.paste(img, at)
    return background


def to_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def ean13_png() -> bytes:
    return to_png(on_canvas(barcode_image()))


@pytest.fixture
def blank_png() -> bytes:
    return to_png(blank_image())
