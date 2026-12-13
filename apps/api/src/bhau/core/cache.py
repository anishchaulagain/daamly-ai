"""Answering a scan without spending a model request.

The plan calls this the primary defence against the daily cap, and the
arithmetic bears that out: fifty requests a day is around twenty-five scans,
and the same product gets photographed repeatedly -- by one person comparing
before buying, by several people in the same week, by anyone who reloads.

Two hashes, answering two different questions:

``sha256``
    The identical file. Somebody re-uploading the screenshot they already
    sent, or a retry after a timeout. Exact, free, and the common case.

``phash``
    The same thing photographed again -- re-encoded, resized, cropped, shot a
    second time from a slightly different angle. A perceptual hash is close
    for all of those, and this is what catches the user who takes three
    pictures of one box.

A hit from *another user's* upload still counts. That is a deliberate
widening of the ownership filter, and it is where most of the saving comes
from: the second person in Kathmandu to photograph a Vostro 3520 gets an
answer for nothing. What is reused is the pipeline's output about a product,
never the other user's scan record -- they get a scan of their own, pointing
at where the answer came from.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from .models import Scan, ScanStatus, Upload
from .scoping import unscoped

logger = logging.getLogger(__name__)

# How close two perceptual hashes must be to count as the same photograph.
#
# imagehash's default is a 64-bit hash, so this is a Hamming distance over 64
# bits. Five is the conventional threshold for "same image, re-encoded": zero
# is too strict to survive a JPEG round trip, and above about ten distinct
# products of the same shape start colliding -- two black laptops on two desks
# are perceptually similar and are not the same listing.
PHASH_DISTANCE = 5

# How old an answer may be and still be served.
#
# Prices move. A week-old comparison is worse than no comparison because it
# looks current, and the whole product is a claim about what something costs
# today.
MAX_AGE = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class CacheHit:
    """An earlier scan that answers this upload."""

    scan_id: UUID
    upload_id: UUID
    exact: bool
    """True for a content-hash match, false for a perceptual one.

    Worth distinguishing in the UI: the same file is unarguable, while the
    same *photograph* is a judgement the user may want to override.
    """

    age: timedelta

    @property
    def reason(self) -> str:
        kind = "an identical file" if self.exact else "a near-identical photo"
        hours = int(self.age.total_seconds() // 3600)
        return f"Answered from {kind} scanned {hours}h ago"


def _hamming(left: str, right: str) -> int:
    """Distance between two hex-encoded perceptual hashes.

    Different lengths mean different hash sizes, which are not comparable at
    all -- returning a large distance rather than raising keeps one odd row
    from failing a lookup.
    """
    if len(left) != len(right):
        return 64

    try:
        return bin(int(left, 16) ^ int(right, 16)).count("1")
    except ValueError:
        return 64


def find_cached_scan(
    session: Session,
    *,
    sha256: str,
    phash: str | None = None,
    now: datetime | None = None,
    max_age: timedelta = MAX_AGE,
) -> CacheHit | None:
    """Find a recent completed scan that already answers this upload.

    Searches across users deliberately -- see the module docstring. Only
    completed scans are eligible: a failed or still-running one has nothing to
    serve, and reusing a half-finished scan would hand back a partial answer
    that looks whole.
    """
    moment = now or datetime.now(UTC)
    cutoff = moment - max_age

    exact = _lookup(session, Upload.sha256 == sha256, cutoff)
    if exact is not None:
        upload_id, scan_id, created = exact
        logger.info("cache hit on sha256 for scan %s", scan_id)
        return CacheHit(
            scan_id=scan_id, upload_id=upload_id, exact=True, age=moment - _aware(created)
        )

    if phash is None:
        return None

    # Perceptual hashes cannot be compared in SQL without an extension, so the
    # recent candidates are pulled back and compared here. The cutoff keeps
    # that set small; a product with thousands of recent uploads would want
    # the bit-distance done in the database.
    for candidate_hash, upload_id, scan_id, created in _recent_with_phash(session, cutoff):
        distance = _hamming(candidate_hash, phash)
        if distance <= PHASH_DISTANCE:
            logger.info("cache hit on phash (distance %d) for scan %s", distance, scan_id)
            return CacheHit(
                scan_id=scan_id, upload_id=upload_id, exact=False, age=moment - _aware(created)
            )

    return None


def _aware(moment: datetime) -> datetime:
    """SQLite hands back naive datetimes; Postgres does not."""
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _lookup(
    session: Session, condition: ColumnElement[bool], cutoff: datetime
) -> tuple[UUID, UUID, datetime] | None:
    row = session.execute(
        unscoped(
            select(Upload.id, Scan.id, Scan.created_at)
            .join(Scan, Scan.upload_id == Upload.id)
            .where(
                condition,
                Scan.status == ScanStatus.COMPLETE,
                Scan.created_at >= cutoff,
                # Never chain a cache hit off another cache hit. The age would
                # be measured from the copy rather than from the scan that
                # actually did the work.
                Scan.cached_from_id.is_(None),
            )
            .order_by(Scan.created_at.desc())
            .limit(1)
        )
    ).first()

    return (row[0], row[1], row[2]) if row else None


def _recent_with_phash(
    session: Session, cutoff: datetime
) -> list[tuple[str, UUID, UUID, datetime]]:
    rows = session.execute(
        unscoped(
            select(Upload.phash, Upload.id, Scan.id, Scan.created_at)
            .join(Scan, Scan.upload_id == Upload.id)
            .where(
                Upload.phash.is_not(None),
                Scan.status == ScanStatus.COMPLETE,
                Scan.created_at >= cutoff,
                Scan.cached_from_id.is_(None),
            )
            .order_by(Scan.created_at.desc())
        )
    ).all()

    return [(row[0], row[1], row[2], row[3]) for row in rows if row[0]]
