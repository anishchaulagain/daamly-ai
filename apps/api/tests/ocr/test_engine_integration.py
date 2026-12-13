"""Seam: PaddleEngine.read(), against the real models.

Marked ``integration`` because it downloads and loads ~130MB of PP-OCR models.
Deselected in CI, run locally with:

    uv run pytest -m integration

What this catches: that PaddleOCR is actually wired correctly -- models load,
inference runs, and line positions come back in a form that restores reading
order. The unit tests cannot catch a broken engine, only broken plumbing
around one.

What this misses: recognition accuracy on real photographs. These fixtures are
cleanly rendered text, so they prove the pipeline works, not that it reads a
blurry shelf label.
"""

from __future__ import annotations

import io

import pytest
from bhau.ocr.engine import PaddleEngine
from bhau.ocr.text import extract_text
from bhau.ocr.tokens import harvest_tokens
from PIL import Image, ImageDraw

pytestmark = pytest.mark.integration


def rendered_quotation() -> bytes:
    """A cleanly rendered quotation, upscaled for legibility."""
    img = Image.new("RGB", (1200, 320), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((40, 30), "New Road Computer Center", fill=(0, 0, 0))
    draw.text((40, 90), "Dell Vostro 15 3520", fill=(0, 0, 0))
    draw.text((40, 150), "Qty 1", fill=(0, 0, 0))
    draw.text((420, 150), "Rate NPR 55,999", fill=(0, 0, 0))
    draw.text((40, 230), "Total NPR 63,279", fill=(0, 0, 0))

    img = img.resize((2400, 640), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def engine() -> PaddleEngine:
    # Module-scoped: loading the models takes several seconds and they are
    # immutable once loaded.
    return PaddleEngine()


def test_reads_text_from_a_rendered_quotation(engine: PaddleEngine) -> None:
    result = extract_text(rendered_quotation(), engine=engine)

    assert "Dell Vostro" in result.text


def test_tabular_columns_come_back_in_reading_order(engine: PaddleEngine) -> None:
    """'Qty 1' and 'Rate NPR 55,999' sit on one row. If the engine's positions
    are not being read correctly, they arrive on separate lines or reversed."""
    result = extract_text(rendered_quotation(), engine=engine)

    row = next(line for line in result.text.splitlines() if "Qty" in line)

    assert row.index("Qty") < row.index("Rate")


def test_recognised_text_feeds_the_token_harvester(engine: PaddleEngine) -> None:
    """The point of the stage: OCR output has to be usable by what comes next."""
    result = extract_text(rendered_quotation(), engine=engine)

    tokens = harvest_tokens(result.text)

    assert 55_999 in tokens.prices_npr
    assert 63_279 in tokens.prices_npr
