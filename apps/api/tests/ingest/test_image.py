"""Seam: normalize_image().

What this catches: EXIF orientation, oversized uploads, and metadata leakage.
Orientation matters more than it looks -- a sideways photo measurably degrades
what the vision model reports, and phone cameras set the tag constantly.

What this misses: visual quality judgments. Whether the resized image is
*pleasant* is not something a test can assert.
"""

from __future__ import annotations

import io

from bhau.ingest.image import MAX_EDGE_PX, normalize_image
from PIL import Image

from .conftest import gradient_image, jpeg_with_exif, to_png


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def test_sideways_photo_is_uprighted() -> None:
    """A photo taken with the phone rotated carries orientation=6. Honouring it
    swaps width and height; ignoring it feeds the vision model a sideways
    product."""
    landscape = gradient_image(size=(640, 480))

    result = normalize_image(jpeg_with_exif(landscape, orientation=6))

    assert (result.width, result.height) == (480, 640)


def test_upright_photo_keeps_its_dimensions() -> None:
    upright = gradient_image(size=(640, 480))

    result = normalize_image(jpeg_with_exif(upright, orientation=1))

    assert (result.width, result.height) == (640, 480)


def test_location_metadata_is_stripped() -> None:
    """An uploaded photo must not carry the user's GPS coordinates onward to a
    third-party model provider."""
    with_gps = jpeg_with_exif(gps=True)
    assert _open(with_gps).getexif().get_ifd(0x8825), "fixture should carry GPS"

    result = normalize_image(with_gps)

    assert not _open(result.data).getexif()


def test_oversized_image_is_capped_on_its_longest_edge() -> None:
    huge = gradient_image(size=(4000, 3000))

    result = normalize_image(to_png(huge))

    assert max(result.width, result.height) == MAX_EDGE_PX


def test_resizing_preserves_aspect_ratio() -> None:
    huge = gradient_image(size=(4000, 2000))

    result = normalize_image(to_png(huge))

    assert result.width / result.height == 2.0


def test_small_image_is_not_upscaled() -> None:
    """Upscaling invents detail that was never photographed and costs tokens
    for pixels carrying no information."""
    small = gradient_image(size=(320, 240))

    result = normalize_image(to_png(small))

    assert (result.width, result.height) == (320, 240)
