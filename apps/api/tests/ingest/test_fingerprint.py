"""Seam: fingerprint() / is_duplicate().

What this catches: exact and near-duplicate detection, which is the primary
defense against the OpenRouter free-tier daily request cap. A duplicate upload
that slips through costs a real API request we cannot get back.

What this misses: semantic similarity. Two different photos of the same phone
are not near-duplicates by perceptual hash, and are not meant to be.
"""

from bhau.ingest.fingerprint import fingerprint, hamming_distance, perceptual_hash

from .conftest import gradient_image, to_jpeg, to_png


def test_sha256_matches_known_digest() -> None:
    # Known-good SHA-256 of b"hello" from an independent source, not recomputed
    # here the same way the implementation computes it.
    assert (
        fingerprint(b"hello").sha256
        == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )


def test_recompressing_an_image_barely_moves_its_perceptual_hash() -> None:
    """The case SHA-256 cannot catch.

    A user re-uploads the same photo after a messaging app recompressed it.
    The bytes differ entirely, so the content hash misses it -- but it is the
    same picture and must not cost a second vision request.
    """
    original = gradient_image()

    lossless = perceptual_hash(to_png(original))
    recompressed = perceptual_hash(to_jpeg(original, quality=85))

    assert hamming_distance(lossless, recompressed) <= 2


def test_structurally_different_images_hash_far_apart(
    gradient_png: bytes, checkerboard_png: bytes
) -> None:
    """The failure that would matter most: collapsing two unrelated products
    into one cached scan, and serving prices for the wrong thing."""
    distance = hamming_distance(
        perceptual_hash(gradient_png),
        perceptual_hash(checkerboard_png),
    )

    assert distance > 10
