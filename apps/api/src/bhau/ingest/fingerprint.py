"""Content fingerprinting for uploaded files."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """Identity of an uploaded file."""

    sha256: str


def fingerprint(data: bytes) -> Fingerprint:
    """Fingerprint raw upload bytes."""
    return Fingerprint(sha256=hashlib.sha256(data).hexdigest())
