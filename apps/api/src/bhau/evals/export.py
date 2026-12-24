"""Turning real scans into eval cases.

The verdict suite needs price tables that came from real searches: invented
ones are tidier than the market and test the wrong thing. A completed scan
already stores what is needed -- its query and the listings it found -- so a
case is those two payloads, copied out.

The identify suite needs real photos and quotations. Scans keep their
original upload, so a case is that file plus labels drafted from what the
scan concluded. Drafted, not trusted: the point of a label is that a person
checked it, so every drafted case says so until someone has.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus, Upload
from bhau.core.storage import BlobNotFoundError, BlobStore, StorageError
from bhau.scan import serde

from .cases import Expected, IdentifyCase, VerdictCase
from .runner import build_table
from .score import query_fields

DRAFTED_NOTE = "Drafted from a scan; check every field, then delete this note."

_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heif": ".heic",
}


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


def _stage_payloads(session: Session, scan: Scan) -> dict[Stage, dict[str, object]]:
    return {
        row.stage: row.payload
        for row in session.scalars(
            select(StageResult).where(
                StageResult.scan_id == scan.id, StageResult.status == StageStatus.SUCCEEDED
            )
        )
        if row.payload
    }


def export_identify_cases(
    session: Session,
    store: BlobStore,
    *,
    limit: int,
    existing: list[IdentifyCase],
    files_dir: Path,
) -> list[IdentifyCase]:
    """Up to ``limit`` new cases from scans whose original was kept.

    The file is copied into ``files_dir`` and the labels are drafted from the
    scan's own query. Fields the scan left empty are left out rather than
    set to null: "the scan did not find it" is not "it is not there".
    """
    known = {case.id for case in existing}
    found: list[IdentifyCase] = []

    scans = session.scalars(
        select(Scan).where(Scan.cached_from_id.is_(None)).order_by(Scan.created_at.desc())
    )

    for scan in scans:
        if len(found) >= limit:
            break

        case_id = f"scan-{str(scan.id)[:8]}"
        if case_id in known:
            continue

        upload = session.scalar(select(Upload).where(Upload.id == scan.upload_id))
        if upload is None:
            continue

        try:
            data = store.get(upload.storage_key)
        except (BlobNotFoundError, StorageError):
            continue

        expect = Expected()
        query = _stage_payloads(session, scan).get(Stage.EXTRACT)
        if query:
            try:
                fields = query_fields(serde.query_from_payload(query))
            except serde.PayloadError:
                fields = {}
            expect = Expected.model_validate({k: v for k, v in fields.items() if v})

        name = case_id + _EXTENSIONS.get(upload.mime_type, "")
        files_dir.mkdir(parents=True, exist_ok=True)
        (files_dir / name).write_bytes(data)

        found.append(
            IdentifyCase(
                id=case_id,
                file=f"{files_dir.name}/{name}",
                expect=expect,
                notes=DRAFTED_NOTE,
            )
        )
        known.add(case_id)

    return found
