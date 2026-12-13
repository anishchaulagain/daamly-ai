"""Seam: fingerprint() / is_duplicate().

What this catches: exact and near-duplicate detection, which is the primary
defense against the OpenRouter free-tier daily request cap. A duplicate upload
that slips through costs a real API request we cannot get back.

What this misses: semantic similarity. Two different photos of the same phone
are not near-duplicates by perceptual hash, and are not meant to be.
"""

from bhau.ingest.fingerprint import fingerprint


def test_sha256_matches_known_digest() -> None:
    # Known-good SHA-256 of b"hello" from an independent source, not recomputed
    # here the same way the implementation computes it.
    assert (
        fingerprint(b"hello").sha256
        == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )
