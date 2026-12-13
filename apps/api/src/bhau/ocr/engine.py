"""The PaddleOCR-backed implementation of :class:`~bhau.ocr.text.OcrEngine`.

Kept behind the narrow ``OcrEngine`` protocol so that nothing else in the
codebase imports PaddleOCR. Everything upstream works against a protocol and
can be tested with a fake, which keeps ~130MB of models out of the unit suite.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from PIL import Image

from .text import TextLine

logger = logging.getLogger(__name__)

# PaddleOCR language pack.
#
# Nepali quotations are overwhelmingly Latin-script for the parts that matter
# to matching -- brands, model numbers and digits -- so English is the default.
# Devanagari recognition needs a separate engine instance (lang="devanagari");
# running both and merging doubles inference cost, so it is a deliberate
# per-call decision rather than something done on every upload.
DEFAULT_LANG = "en"


class PaddleEngine:
    """Reads text using PaddleOCR's PP-OCR models.

    Models are loaded lazily on first use. Construction is therefore cheap, and
    importing this module costs nothing -- which matters because the API
    process should not pay for OCR models it may never use.
    """

    def __init__(
        self,
        lang: str = DEFAULT_LANG,
        *,
        enable_mkldnn: bool = False,
    ) -> None:
        self._lang = lang
        # MKLDNN is off by default deliberately.
        #
        # With oneDNN enabled, paddle 3.x raises
        #   NotImplementedError: ConvertPirAttribute2RuntimeAttribute not
        #   support [pir::ArrayAttribute<pir::DoubleAttribute>]
        # during text detection on Windows CPU builds. Disabling it costs some
        # speed and makes inference actually run.
        self._enable_mkldnn = enable_mkldnn
        self._ocr: Any | None = None

    def _engine(self) -> Any:
        if self._ocr is None:
            from paddleocr import PaddleOCR

            logger.info("loading PaddleOCR models (lang=%s)", self._lang)
            self._ocr = PaddleOCR(
                lang=self._lang,
                enable_mkldnn=self._enable_mkldnn,
                # Document-level preprocessing is skipped: ingest has already
                # applied EXIF orientation and bounded the image, so these
                # stages add latency without adding information.
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
        return self._ocr

    def read(self, image: Image.Image) -> list[TextLine]:
        """Recognise every line of text in an image."""
        results = self._engine().predict(np.asarray(image.convert("RGB")))

        lines: list[TextLine] = []
        for page in results:
            texts = page.get("rec_texts") or []
            scores = page.get("rec_scores") or []
            boxes = page.get("rec_boxes")
            polys = page.get("rec_polys") or page.get("dt_polys") or []

            for index, text in enumerate(texts):
                if not text:
                    continue

                top, left = _position(index, boxes, polys)
                lines.append(
                    TextLine(
                        text=text,
                        confidence=float(scores[index]) if index < len(scores) else 0.0,
                        top=top,
                        left=left,
                    )
                )

        return lines


def _position(index: int, boxes: Any, polys: Any) -> tuple[int, int]:
    """Top-left corner of a detected line, used to restore reading order.

    Prefers the axis-aligned box; falls back to the minimum corner of the
    polygon, which is what rotated detections provide.
    """
    try:
        if boxes is not None and index < len(boxes):
            x1, y1 = np.asarray(boxes[index]).reshape(-1)[:2]
            return int(y1), int(x1)

        if index < len(polys):
            corners = np.asarray(polys[index]).reshape(-1, 2)
            return int(corners[:, 1].min()), int(corners[:, 0].min())
    except (ValueError, TypeError, IndexError) as exc:
        logger.debug("could not read box for line %d: %s", index, exc)

    # Without a position the line still carries its text; it simply sorts to
    # the top rather than being dropped.
    return 0, 0
