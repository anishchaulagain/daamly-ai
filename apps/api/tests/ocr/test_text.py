"""Seam: extract_text().

What this catches: turning a detector's raw line output into text the later
stages can actually use -- in reading order, with unreliable lines dropped.

The OCR engine is injected, so these run offline in milliseconds against a
fake. The real PaddleOCR engine is exercised separately under the
``integration`` marker, because it loads ~130MB of models.

What this misses: recognition accuracy. Whether Paddle reads a blurry label
correctly is not something a unit test can assert.
"""

from __future__ import annotations

from bhau.ocr.text import MIN_LINE_CONFIDENCE, OcrResult, TextLine, extract_text

from .conftest import blank_image, to_png


class FakeEngine:
    """An OCR engine that returns whatever the test hands it."""

    def __init__(self, lines: list[TextLine]) -> None:
        self._lines = lines
        self.calls = 0

    def read(self, image: object) -> list[TextLine]:
        self.calls += 1
        return self._lines


def line(text: str, *, top: int = 0, left: int = 0, confidence: float = 0.99) -> TextLine:
    return TextLine(text=text, confidence=confidence, top=top, left=left)


# A real, decodable image. extract_text() opens it before reaching the engine,
# so a fake header would short-circuit every test into the unreadable path --
# and they would all pass for entirely the wrong reason.
IMAGE = to_png(blank_image((80, 60)))


def test_lines_are_returned_in_reading_order() -> None:
    """Detectors emit boxes in detection order, which is not reading order.

    A quotation read bottom-up would hand the extraction stage a total before
    the item it belongs to.
    """
    engine = FakeEngine(
        [
            line("Total: NPR 63,279", top=300),
            line("New Road Computer Center", top=20),
            line("Item: Dell Vostro 15 3520", top=160),
        ]
    )

    result = extract_text(IMAGE, engine=engine)

    assert result.text.splitlines() == [
        "New Road Computer Center",
        "Item: Dell Vostro 15 3520",
        "Total: NPR 63,279",
    ]


def test_columns_on_one_row_read_left_to_right() -> None:
    """Quotations are tabular. 'Qty: 1' and 'Rate: NPR 55,999' sit on the same
    row, and reversing them scrambles the line."""
    engine = FakeEngine(
        [
            line("Rate: NPR 55,999", top=200, left=400),
            line("Qty: 1", top=204, left=40),
        ]
    )

    result = extract_text(IMAGE, engine=engine)

    assert result.text == "Qty: 1 Rate: NPR 55,999"


def test_slight_vertical_jitter_still_counts_as_one_row() -> None:
    """Detected boxes on a printed row are never pixel-aligned."""
    engine = FakeEngine(
        [
            line("second", top=203, left=300),
            line("first", top=198, left=100),
        ]
    )

    assert extract_text(IMAGE, engine=engine).text == "first second"


def test_low_confidence_lines_are_dropped() -> None:
    """A misread line is worse than a missing one.

    Garbage here flows straight into model-number and price harvesting, where
    it becomes a confident search for a product that does not exist.
    """
    engine = FakeEngine(
        [
            line("Dell Vostro 15 3520", top=10, confidence=0.97),
            line("|||i1l", top=60, confidence=0.21),
        ]
    )

    result = extract_text(IMAGE, engine=engine)

    assert result.text == "Dell Vostro 15 3520"
    assert len(result.lines) == 1


def test_dropped_lines_are_still_counted() -> None:
    """A page that is mostly unreadable should be visible as such, rather than
    silently returning a confident-looking fragment."""
    engine = FakeEngine(
        [
            line("readable", top=10, confidence=0.95),
            line("junk", top=60, confidence=0.1),
            line("more junk", top=110, confidence=0.2),
        ]
    )

    result = extract_text(IMAGE, engine=engine)

    assert result.discarded_lines == 2


def test_an_image_with_no_text_yields_an_empty_result() -> None:
    result = extract_text(IMAGE, engine=FakeEngine([]))

    assert result.text == ""
    assert result.lines == ()


def test_unreadable_bytes_yield_an_empty_result_without_calling_the_engine() -> None:
    """Loading a corrupt image must not reach the model at all -- that is a
    slow way to get the same answer."""
    engine = FakeEngine([line("never used")])

    result = extract_text(b"this is not an image", engine=engine)

    assert result == OcrResult()
    assert engine.calls == 0


def test_confidence_floor_is_set_conservatively() -> None:
    assert 0.3 <= MIN_LINE_CONFIDENCE <= 0.8
