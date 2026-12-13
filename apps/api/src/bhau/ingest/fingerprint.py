"""Content fingerprinting for uploaded files."""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

import imagehash
from PIL import Image

# Perceptual hash side length. 8 yields a 64-bit hash, the standard trade-off
# between discrimination and tolerance to recompression.
_HASH_SIZE = 8

# Maximum Hamming distance still considered the same picture.
#
# Deliberately conservative. The two failure modes are not symmetric: missing a
# duplicate costs one API request, while wrongly merging two uploads serves the
# user prices for a product they did not photograph. We would rather re-scan.
NEAR_DUPLICATE_THRESHOLD = 4


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """Identity of an uploaded file."""

    sha256: str


def fingerprint(data: bytes) -> Fingerprint:
    """Fingerprint raw upload bytes."""
    return Fingerprint(sha256=hashlib.sha256(data).hexdigest())


def perceptual_hash(image_data: bytes) -> str:
    """Perceptual hash of an image, as a hex string.

    Survives recompression, minor resizing and small quality changes -- the
    transformations a photo picks up on its way through a messaging app.
    """
    with Image.open(io.BytesIO(image_data)) as img:
        return str(imagehash.phash(img, hash_size=_HASH_SIZE))


def hamming_distance(a: str, b: str) -> int:
    """Number of differing bits between two perceptual hashes.

    0 means visually identical; larger means less alike.
    """
    return int(imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b))


def is_near_duplicate(a: str, b: str, threshold: int = NEAR_DUPLICATE_THRESHOLD) -> bool:
    """Whether two perceptual hashes represent the same picture.

    Pass a tighter ``threshold`` to demand closer similarity.
    """
    return hamming_distance(a, b) <= threshold
