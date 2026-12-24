"""Turning real scans into verdict cases.

The verdict suite needs price tables that came from real searches: invented
ones are tidier than the market and test the wrong thing. A completed scan
already stores what is needed -- its query and the listings it found -- so a
case is those two payloads, copied out.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus
from bhau.scan import serde

from .cases import VerdictCase
from .runner import build_table


def export_verdict_cases(
    session: Session, *, limit: int, existing: list[VerdictCase]
) -> list[VerdictCase]:
    """Up to ``limit`` new cases from completed scans, newest first.

    Scans already exported are skipped, and so are scans whose saved listings
    no longer produce a priced table under today's matching rules -- a case
    with nothing to explain tests nothing.
    """
    known = {case.id for case in existing}
    found: list[VerdictCase] = []

    scans = session.scalars(
        select(Scan).where(Scan.status == ScanStatus.COMPLETE).order_by(Scan.created_at.desc())
    )

    for scan in scans:
        if len(found) >= limit:
            break

        case_id = f"scan-{str(scan.id)[:8]}"
        if case_id in known:
            continue

        payloads = {
            row.stage: row.payload
            for row in session.scalars(
                select(StageResult).where(
                    StageResult.scan_id == scan.id,
                    StageResult.status == StageStatus.SUCCEEDED,
                    StageResult.stage.in_((Stage.EXTRACT, Stage.SEARCH)),
                )
            )
        }
        query, search = payloads.get(Stage.EXTRACT), payloads.get(Stage.SEARCH)
        if not query or not search or not isinstance(search.get("listings"), list):
            continue

        try:
            product = serde.query_from_payload(query).display_name
        except serde.PayloadError:
            continue

        case = VerdictCase(
            id=case_id, product=product or "unidentified", query=query, listings=search["listings"]
        )
        try:
            if not build_table(case).has_prices:
                continue
        except serde.PayloadError:
            continue

        found.append(case)
        known.add(case_id)

    return found
