"""The saved inputs the suites run over, and what each should produce.

Cases are JSON so they can be written and corrected by hand. A field left out
of ``expect`` is not scored; a field set to ``null`` is scored as "should be
empty". The difference matters: a photo of a phone from the back shows no
model number, and the right answer there is no model number, not any model
number.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# apps/api/src/bhau/evals/cases.py -> apps/api/evals
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "evals"

IDENTIFY_DIR = "identify"
VERDICT_DIR = "verdict"
RESULTS_DIR = "results"
CASES_FILE = "cases.json"


class CaseError(ValueError):
    """A cases file that cannot be read. Raised before any money is spent."""


class Expected(BaseModel):
    """What the scan should conclude about one input.

    Only the fields actually written in the case are scored, which
    ``model_fields_set`` tells apart from fields left at their default.
    """

    model_config = ConfigDict(extra="forbid")

    brand: str | None = None
    model: str | None = None
    category: str | None = None
    storage: str | None = None
    ram: str | None = None
    cpu: str | None = None
    color: str | None = None

    def scored(self) -> dict[str, str | None]:
        """The fields this case scores, with their expected values."""
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class IdentifyCase(BaseModel):
    """A photo or quotation, labelled.

    Used by both the identify and extract suites: one model call per input
    answers both, so running them together costs no more than either.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    file: str
    """Path relative to ``evals/identify/``."""

    expect: Expected = Field(default_factory=Expected)

    unsure: bool = False
    """The input does not show enough to identify the product -- blurred,
    cropped, a generic box. The right answer is low confidence, and a
    confident answer is scored as a failure whatever it says."""

    notes: str = ""


class VerdictCase(BaseModel):
    """A price comparison saved from a real scan.

    Stored as the scan's own extract and search payloads, so the table the
    model sees is rebuilt by the same matching and statistics code a scan
    uses. A change there changes the eval too, which is the point.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    product: str
    query: dict[str, Any]
    listings: list[dict[str, Any]]
    notes: str = ""


def _read(path: Path) -> list[Any]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CaseError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, list):
        raise CaseError(f"{path} must hold a JSON array of cases")
    return raw


def _unique_ids[T: (IdentifyCase, VerdictCase)](cases: list[T], path: Path) -> list[T]:
    seen: set[str] = set()
    for case in cases:
        if case.id in seen:
            raise CaseError(f"{path} has two cases with the id {case.id!r}")
        seen.add(case.id)
    return cases


def load_identify_cases(data_dir: Path = DEFAULT_DATA_DIR) -> list[IdentifyCase]:
    """Every identify case, checked: valid shape, unique ids, files present."""
    path = data_dir / IDENTIFY_DIR / CASES_FILE
    try:
        cases = [IdentifyCase.model_validate(item) for item in _read(path)]
    except ValidationError as exc:
        raise CaseError(f"{path}: {exc}") from exc

    missing = [case.file for case in cases if not (data_dir / IDENTIFY_DIR / case.file).is_file()]
    if missing:
        raise CaseError(f"{path} names files that do not exist: {', '.join(missing)}")

    return _unique_ids(cases, path)


def load_verdict_cases(data_dir: Path = DEFAULT_DATA_DIR) -> list[VerdictCase]:
    path = data_dir / VERDICT_DIR / CASES_FILE
    try:
        cases = [VerdictCase.model_validate(item) for item in _read(path)]
    except ValidationError as exc:
        raise CaseError(f"{path}: {exc}") from exc
    return _unique_ids(cases, path)


def save_verdict_cases(cases: list[VerdictCase], data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    path = data_dir / VERDICT_DIR / CASES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [case.model_dump(exclude_defaults=True) for case in cases]
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def save_identify_cases(cases: list[IdentifyCase], data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    path = data_dir / IDENTIFY_DIR / CASES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            **case.model_dump(exclude_defaults=True, exclude={"expect"}),
            "expect": case.expect.model_dump(include=case.expect.model_fields_set),
        }
        for case in cases
    ]
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
