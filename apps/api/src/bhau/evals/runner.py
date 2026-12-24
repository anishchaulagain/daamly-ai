"""Running the suites: the scan's own stages, minus the database.

The identify and extract suites go through ingest, the vision model or the
quotation reader, OCR and fusion exactly as a scan does. The verdict suite
rebuilds each saved table with the scan's matching and statistics code. An
eval that ran a copy of the pipeline would measure the copy.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from bhau.extract.fuse import fuse
from bhau.extract.reader import MAX_TEXT_CHARS, TextReader
from bhau.ingest.stage import IngestResult, UnsupportedUploadError, ingest
from bhau.llm.pricing import PriceBook
from bhau.match.match import match_all
from bhau.ocr.barcode import Barcode, decode_barcodes
from bhau.ocr.text import OcrEngine, extract_text
from bhau.ocr.tokens import harvest_tokens
from bhau.reason.stats import PriceTable, build_price_table
from bhau.reason.verdict import VerdictClient, VerdictError, build_prompt
from bhau.scan import serde
from bhau.vision.client import ProductIdentity, VisionClient, VisionError

from .cases import IDENTIFY_DIR, IdentifyCase, VerdictCase
from .meter import Call, MeteredProvider
from .score import CaseScore, score_identity, score_query, score_verdict

logger = logging.getLogger(__name__)

IDENTIFY = "identify"
EXTRACT = "extract"
VERDICT = "verdict"
SUITES = (IDENTIFY, EXTRACT, VERDICT)


class PreparationError(ValueError):
    """A case that cannot be run at all. Raised before any money is spent."""


# --- preparing: local work only ----------------------------------------------


@dataclass(frozen=True, slots=True)
class PreparedInput:
    case: IdentifyCase
    ingested: IngestResult


@dataclass(frozen=True, slots=True)
class PreparedTable:
    case: VerdictCase
    table: PriceTable


def prepare_inputs(cases: Sequence[IdentifyCase], data_dir: Path) -> list[PreparedInput]:
    """Ingest every input, so an unreadable file stops the run before it starts."""
    prepared: list[PreparedInput] = []
    for case in cases:
        path = data_dir / IDENTIFY_DIR / case.file
        try:
            ingested = ingest(path.read_bytes(), path.name)
        except UnsupportedUploadError as exc:
            raise PreparationError(f"case {case.id}: {exc}") from exc
        if ingested.image is None and not ingested.text.strip():
            raise PreparationError(f"case {case.id}: {case.file} has no image and no text")
        prepared.append(PreparedInput(case, ingested))
    return prepared


def build_table(case: VerdictCase) -> PriceTable:
    """The table a scan would have shown for this saved search."""
    query = serde.query_from_payload(case.query)
    listings = [serde.listing_from_payload(item) for item in case.listings]
    return build_price_table(match_all(query, listings))


def prepare_tables(cases: Sequence[VerdictCase]) -> list[PreparedTable]:
    prepared: list[PreparedTable] = []
    for case in cases:
        try:
            table = build_table(case)
        except serde.PayloadError as exc:
            raise PreparationError(f"case {case.id}: {exc}") from exc
        if not table.has_prices:
            raise PreparationError(f"case {case.id}: no priced listing survives matching")
        prepared.append(PreparedTable(case, table))
    return prepared


# --- estimating ---------------------------------------------------------------

# Rough by design: the point is to tell "a few cents" from "a few dollars"
# before spending either. The real figure is in the results afterwards.
_CHARS_PER_TOKEN = 4
_IDENTITY_PROMPT_TOKENS = 350
_MAX_IMAGE_TOKENS = 1_600
_PIXELS_PER_TOKEN = 750
# Output includes the model's thinking, which dwarfs the JSON it returns.
_IDENTITY_OUTPUT_TOKENS = 800
_VERDICT_OUTPUT_TOKENS = 1_200
_VERDICT_SYSTEM_TOKENS = 250


@dataclass(frozen=True, slots=True)
class PlannedCall:
    model: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class Estimate:
    calls: int
    usd: float
    unpriced_models: list[str] = field(default_factory=list)
    """Models with no known price. Their calls are left out of ``usd``."""


def plan_inputs(
    prepared: Sequence[PreparedInput], vision_model: str, text_model: str
) -> list[PlannedCall]:
    planned: list[PlannedCall] = []
    for item in prepared:
        image = item.ingested.image
        if image is not None:
            image_tokens = min(image.width * image.height // _PIXELS_PER_TOKEN, _MAX_IMAGE_TOKENS)
            planned.append(
                PlannedCall(
                    vision_model, image_tokens + _IDENTITY_PROMPT_TOKENS, _IDENTITY_OUTPUT_TOKENS
                )
            )
        else:
            text_tokens = min(len(item.ingested.text), MAX_TEXT_CHARS) // _CHARS_PER_TOKEN
            planned.append(
                PlannedCall(
                    text_model, text_tokens + _IDENTITY_PROMPT_TOKENS, _IDENTITY_OUTPUT_TOKENS
                )
            )
    return planned


def plan_tables(prepared: Sequence[PreparedTable], text_model: str) -> list[PlannedCall]:
    return [
        PlannedCall(
            text_model,
            len(build_prompt(item.case.product, item.table)) // _CHARS_PER_TOKEN
            + _VERDICT_SYSTEM_TOKENS,
            _VERDICT_OUTPUT_TOKENS,
        )
        for item in prepared
    ]


def estimate(planned: Sequence[PlannedCall], prices: PriceBook) -> Estimate:
    usd = 0.0
    unpriced: set[str] = set()
    for call in planned:
        price = prices.price(call.model)
        if price is None:
            unpriced.add(call.model)
            continue
        usd += (call.input_tokens * price.input + call.output_tokens * price.output) / 1_000_000
    return Estimate(calls=len(planned), usd=round(usd, 4), unpriced_models=sorted(unpriced))


# --- running ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CaseOutcome:
    suite: str
    case_id: str
    score: CaseScore | None
    """``None`` when the case errored before there was anything to score."""

    error: str | None = None
    calls: list[Call] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.score is not None and self.score.passed


Progress = Callable[[str], None]


def _silent(_: str) -> None:
    return None


def _ocr_text(ingested: IngestResult, engine: OcrEngine | None) -> str:
    """What the OCR stage would have read."""
    if ingested.pdf is not None and not ingested.needs_ocr:
        return ingested.text
    if engine is None or ingested.image is None:
        return ingested.text
    try:
        return extract_text(ingested.image.data, engine).text
    except Exception as exc:
        # A scan continues without OCR; so does the eval, and says so.
        logger.warning("OCR failed, continuing without it: %s", exc)
        return ingested.text


def _barcodes(ingested: IngestResult) -> list[Barcode]:
    if ingested.image is None:
        return []
    try:
        return decode_barcodes(ingested.image.data)
    except Exception:
        return []


def _identify(item: PreparedInput, vision: VisionClient, reader: TextReader) -> ProductIdentity:
    if item.ingested.image is not None:
        return vision.identify(item.ingested.image.data, "image/jpeg")
    return reader.identify(item.ingested.text)


def run_inputs(
    prepared: Sequence[PreparedInput],
    *,
    suites: Sequence[str],
    vision: VisionClient,
    reader: TextReader,
    meter: MeteredProvider,
    ocr_engine: OcrEngine | None,
    progress: Progress = _silent,
) -> list[CaseOutcome]:
    """One model call per input, scored for identify, extract or both."""
    outcomes: list[CaseOutcome] = []
    for index, item in enumerate(prepared, start=1):
        case = item.case
        mark = len(meter.calls)

        try:
            identity = _identify(item, vision, reader)
        except VisionError as exc:
            calls = meter.since(mark)
            outcomes += [CaseOutcome(suite, case.id, None, str(exc), calls) for suite in suites]
            progress(f"[{index}/{len(prepared)}] {case.id}: error: {exc}")
            continue

        calls = meter.since(mark)
        scores: list[str] = []

        if IDENTIFY in suites:
            score = score_identity(identity, case.expect, unsure=case.unsure)
            outcomes.append(CaseOutcome(IDENTIFY, case.id, score, calls=calls))
            scores.append(f"identify {'pass' if score.passed else 'FAIL'}")

        if EXTRACT in suites:
            text = _ocr_text(item.ingested, ocr_engine)
            query = fuse(identity, harvest_tokens(text), _barcodes(item.ingested))
            score = score_query(query, case.expect, unsure=case.unsure)
            # The call is counted once, against whichever suite came first.
            outcomes.append(
                CaseOutcome(EXTRACT, case.id, score, calls=[] if IDENTIFY in suites else calls)
            )
            scores.append(f"extract {'pass' if score.passed else 'FAIL'}")

        progress(f"[{index}/{len(prepared)}] {case.id}: {', '.join(scores)}")

    return outcomes


def run_tables(
    prepared: Sequence[PreparedTable],
    *,
    verdict: VerdictClient,
    meter: MeteredProvider,
    progress: Progress = _silent,
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    for index, item in enumerate(prepared, start=1):
        mark = len(meter.calls)
        try:
            answer = verdict.explain(item.case.product, item.table)
        except VerdictError as exc:
            outcomes.append(CaseOutcome(VERDICT, item.case.id, None, str(exc), meter.since(mark)))
            progress(f"[{index}/{len(prepared)}] {item.case.id}: error: {exc}")
            continue

        score = score_verdict(answer, item.table)
        outcomes.append(CaseOutcome(VERDICT, item.case.id, score, calls=meter.since(mark)))
        progress(f"[{index}/{len(prepared)}] {item.case.id}: {'pass' if score.passed else 'FAIL'}")
    return outcomes
