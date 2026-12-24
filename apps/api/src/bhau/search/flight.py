"""Reading the data a Next.js App Router page ships with it.

More stores are built on Next.js every year, and an App Router page does not
put its products in the HTML as cards: it renders them in the browser from a
"flight" payload, the React Server Components stream, which the server
inlines as a run of ``self.__next_f.push([1, "..."])`` scripts. The products
are in there as plain JSON objects, so a store whose cards are invisible to
an HTML parser is still readable without running any JavaScript.

The payload's own format is React's and changes between versions, so nothing
here depends on it. The chunks are joined back into one string, and JSON
objects are found in it by trying to decode one wherever one could start.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any

_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,\s*"((?:[^"\\]|\\.)*)"\]\)', re.DOTALL)
_DECODER = json.JSONDecoder()


def flight_payload(html: str) -> str:
    """The page's flight payload as one string; empty when it has none.

    Each chunk is a JavaScript string literal, which for these is also a JSON
    string literal, so it is decoded as one. A chunk that will not decode is
    skipped rather than allowed to cost the rest.
    """
    parts = []
    for match in _CHUNK.finditer(html):
        try:
            parts.append(json.loads(f'"{match.group(1)}"'))
        except ValueError:
            continue
    return "".join(parts)


def find_objects(
    payload: str, opening: str, keep: Callable[[dict[str, Any]], bool]
) -> Iterator[dict[str, Any]]:
    """Every JSON object in ``payload`` that starts with ``opening`` and
    passes ``keep``.

    ``opening`` is the object's first characters, such as ``{"id":``, which
    narrows the places worth trying from every brace to a handful.
    """
    start = payload.find(opening)
    while start != -1:
        try:
            found, _ = _DECODER.raw_decode(payload, start)
        except ValueError:
            found = None
        if isinstance(found, dict) and keep(found):
            yield found
        start = payload.find(opening, start + 1)
