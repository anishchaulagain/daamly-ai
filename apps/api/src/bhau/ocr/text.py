"""Turning OCR engine output into usable text.

Two things happen here that the engine does not do for us: lines are put into
reading order, and unreliable ones are dropped.

Both matter downstream. Text from here flows straight into model-number and
price harvesting, so a misread line does not stay a cosmetic problem -- it
becomes a confident search for a product that does not exist.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from typing import Protocol

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

# Minimum per-line recognition confidence.
#
# Conservative on purpose. A missing line costs a little recall; a misread one
# poisons the search query and every price statistic computed from it.
MIN_LINE_CONFIDENCE = 0.5

# Vertical tolerance, in pixels, for treating two lines as the same row.
#
# Quotations are tabular -- "Qty: 1" and "Rate: NPR 55,999" sit side by side --
# and detected boxes on a printed row are never pixel-aligned.
_ROW_TOLERANCE_PX = 12


@dataclass(frozen=True, slots=True)
class TextLine:
    """One recognised line, with where it sat on the page."""

    text: str
    confidence: float
    top: int = 0
    left: int = 0


class OcrEngine(Protocol):
    """Anything that can read lines of text out of an image.

    Narrow on purpose: it keeps PaddleOCR -- and its ~130MB of models -- out of
    every test that merely needs *some* text to work with.
    """

    def read(self, image: Image.Image) -> list[TextLine]: ...


@dataclass(frozen=True, slots=True)
class OcrResult:
    """What OCR could recover from an image."""

    lines: tuple[TextLine, ...] = ()
    discarded_lines: int = 0
    """Lines dropped below the confidence floor.

    Surfaced rather than swallowed so a mostly-unreadable page is visible as
    such, instead of returning a confident-looking fragment.
    """

    text: str = field(default="")

    @property
    def is_empty(self) -> bool:
        return not self.lines


def _in_reading_order(lines: list[TextLine]) -> list[list[TextLine]]:
    """Group lines into rows, top to bottom, each ordered left to right."""
    rows: list[list[TextLine]] = []

    for current in sorted(lines, key=lambda line: (line.top, line.left)):
        if rows and abs(current.top - rows[-1][0].top) <= _ROW_TOLERANCE_PX:
            rows[-1].append(current)
        else:
            rows.append([current])

    return [sorted(row, key=lambda line: line.left) for row in rows]


def extract_text(
    image_data: bytes,
    engine: OcrEngine,
    *,
    min_confidence: float = MIN_LINE_CONFIDENCE,
) -> OcrResult:
    """Read text from an image.

    Returns an empty result for unreadable bytes without ever reaching the
    engine -- loading a model is a slow way to arrive at the same answer.
    """
    try:
        with Image.open(io.BytesIO(image_data)) as img:
            recognised = engine.read(img.convert("RGB"))
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.info("OCR skipped, image unreadable: %s", exc)
        return OcrResult()

    kept = [line for line in recognised if line.confidence >= min_confidence]
    discarded = len(recognised) - len(kept)

    if discarded:
        logger.info("dropped %d low-confidence OCR line(s)", discarded)

    rows = _in_reading_order(kept)

    return OcrResult(
        lines=tuple(line for row in rows for line in row),
        discarded_lines=discarded,
        text="\n".join(" ".join(line.text for line in row) for row in rows),
    )
