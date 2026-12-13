"""Image normalization for the ingest stage.

Every uploaded image passes through here before anything else sees it, so the
rest of the pipeline can assume one consistent shape: upright, bounded, and
carrying no metadata we would not want to hand to a third party.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pillow_heif
from PIL import Image, ImageOps

# HEIC is the default iPhone camera format and arrives constantly from real
# users. Registering the opener here means every caller gets HEIC support
# simply by importing this module.
pillow_heif.register_heif_opener()

# Longest-edge cap, in pixels.
#
# Vision models downscale their input anyway, so pixels above this bound cost
# upload bandwidth and request size without adding anything the model can see.
MAX_EDGE_PX = 1536

# Re-encode quality. High enough that small printed model numbers stay legible
# for OCR, low enough to keep requests small.
_JPEG_QUALITY = 90


@dataclass(frozen=True, slots=True)
class NormalizedImage:
    """An image ready for the vision and OCR stages."""

    data: bytes
    width: int
    height: int
    source_format: str


def normalize_image(image_data: bytes) -> NormalizedImage:
    """Upright, bound and de-identify an uploaded image.

    Three things happen, in order:

    1. EXIF orientation is applied, then discarded. Phone cameras record the
       rotation rather than rotating the pixels, and a sideways product image
       measurably degrades what the vision model reports.
    2. The longest edge is capped at :data:`MAX_EDGE_PX`. Images already
       smaller are left alone -- upscaling invents detail nobody photographed.
    3. The image is re-encoded from pixels alone, which drops every remaining
       EXIF field. GPS coordinates in particular must not travel onward to a
       third-party model provider.
    """
    with Image.open(io.BytesIO(image_data)) as img:
        source_format = img.format or "UNKNOWN"

        # Applies the orientation tag and removes it from the result.
        upright = ImageOps.exif_transpose(img) or img

        if max(upright.size) > MAX_EDGE_PX:
            upright.thumbnail((MAX_EDGE_PX, MAX_EDGE_PX), Image.Resampling.LANCZOS)

        rgb = upright.convert("RGB")

        # Saving from a freshly converted image writes no EXIF block at all,
        # which is what strips the location data.
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=_JPEG_QUALITY)

        return NormalizedImage(
            data=buf.getvalue(),
            width=rgb.width,
            height=rgb.height,
            source_format=source_format,
        )
