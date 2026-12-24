"""Log lines that say which scan they belong to.

Several scans run at once, each in its own thread, and their log lines
interleave. Every line is tagged with the scan it came from, so one scan's
story can be pulled out of the stream. In JSON form (``BHAU_LOG_FORMAT=json``)
each line is one object a log pipeline can index; the text form is for a
terminal.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Literal

from .context import current

LogFormat = Literal["text", "json"]

_HANDLER_MARK = "_bhau_handler"


class ScanContextFilter(logging.Filter):
    """Adds ``scan_id`` and ``user_id`` to every record, or ``-`` outside a scan."""

    def filter(self, record: logging.LogRecord) -> bool:
        context = current()
        record.scan_id = str(context.scan_id) if context and context.scan_id else "-"
        record.user_id = str(context.user_id) if context else "-"
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
            "scan_id": getattr(record, "scan_id", "-"),
            "user_id": getattr(record, "user_id", "-"),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


TEXT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s [scan %(scan_id)s] %(message)s"


def configure_logging(log_format: LogFormat = "text", level: int = logging.INFO) -> None:
    """Send the service's own logs (the ``bhau`` logger tree) to stderr.

    Only ``bhau`` is configured, not the root logger, so uvicorn keeps its own
    access log format and a test's log capture is left alone. Calling it
    again replaces the handler rather than adding a second one.
    """
    logger = logging.getLogger("bhau")
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)

    handler = logging.StreamHandler()
    setattr(handler, _HANDLER_MARK, True)
    handler.addFilter(ScanContextFilter())
    handler.setFormatter(
        JsonFormatter() if log_format == "json" else logging.Formatter(TEXT_FORMAT)
    )

    logger.addHandler(handler)
    logger.setLevel(level)
