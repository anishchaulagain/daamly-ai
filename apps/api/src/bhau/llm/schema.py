"""Asking for JSON, and reading what comes back.

Two halves of one problem. :func:`strict_schema` turns a pydantic model into
the JSON schema providers enforce: every property required and nothing
extra allowed, which both Anthropic's and OpenAI's structured outputs
demand. :func:`parse_json` reads an answer whether or not that enforcement
happened, because through a gateway it often does not.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel

from .types import LLMOutputError

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

# Keywords that carry no constraint and that strict modes reject or ignore.
_DROPPED_KEYS = frozenset({"title", "default"})


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema for ``model``, tightened for structured outputs.

    Answer models are kept flat, so there are no ``$defs`` to resolve; one
    appearing means a nested model was added, and is refused loudly rather
    than sent as a schema the provider may reject.
    """
    schema = model.model_json_schema()
    if "$defs" in schema:
        raise ValueError(f"{model.__name__} nests models; answer schemas must be flat")
    tightened = _tighten(schema)
    assert isinstance(tightened, dict)
    return tightened


def _tighten(node: Any) -> Any:
    if isinstance(node, list):
        return [_tighten(item) for item in node]
    if not isinstance(node, dict):
        return node

    tightened = {key: _tighten(value) for key, value in node.items() if key not in _DROPPED_KEYS}
    if tightened.get("type") == "object" and "properties" in tightened:
        tightened["additionalProperties"] = False
        tightened["required"] = list(tightened["properties"])
    return tightened


def parse_json(text: str) -> dict[str, object]:
    """The JSON object in a model's answer.

    Models wrap JSON in markdown fences whatever they are asked, and without
    enforced structure some add a sentence first. Both are tolerated; an
    answer with no object in it is not.
    """
    fenced = _JSON_FENCE.search(text)
    candidate = fenced.group(1) if fenced else text.strip()

    if not candidate.startswith("{"):
        start, end = candidate.find("{"), candidate.rfind("}")
        if start == -1 or end <= start:
            raise LLMOutputError("The model did not answer with JSON")
        candidate = candidate[start : end + 1]

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise LLMOutputError(f"The model's JSON could not be read: {exc.msg}") from exc

    if not isinstance(parsed, dict):
        raise LLMOutputError(
            f"The model answered with a JSON {type(parsed).__name__}, not an object"
        )
    return parsed
