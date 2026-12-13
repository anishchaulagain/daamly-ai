"""Fixtures for the vision stage.

The catalog below mirrors the shape OpenRouter's /api/v1/models actually
returns, and uses real model IDs observed in December 2026. It deliberately
includes the awkward cases: paid vision models, free text-only models, and --
the one that bites -- free models that accept image input but cannot answer a
chat request at all.
"""

from __future__ import annotations

from typing import Any

import pytest


def _model(
    model_id: str,
    *,
    inputs: list[str],
    outputs: list[str],
    free: bool,
    context: int = 128_000,
) -> dict[str, Any]:
    price = "0" if free else "0.00000015"
    return {
        "id": model_id,
        "name": model_id.split("/")[-1],
        "context_length": context,
        "architecture": {
            "input_modalities": inputs,
            "output_modalities": outputs,
            "modality": f"{'+'.join(inputs)}->{'+'.join(outputs)}",
        },
        "pricing": {"prompt": price, "completion": price, "image": price, "request": "0"},
    }


# Real IDs observed on OpenRouter in December 2026.
FREE_VISION_CHAT = [
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "meta/muse-ember-1.1:free",
]

# These accept image input and are free, but they are embedding and reranking
# models -- they return vectors and scores, not text. Sending a product
# identification prompt to one fails at runtime, so selection must exclude them
# on output modality rather than assuming image input implies a chat model.
FREE_IMAGE_NOT_CHAT = [
    "nvidia/nemotron-3.5-embed-8b:free",
    "nvidia/nemotron-3.5-embed-1b:free",
    "nvidia/nemotron-3.5-rerank-8b:free",
]


@pytest.fixture
def catalog() -> dict[str, Any]:
    """A realistic /api/v1/models payload."""
    data: list[dict[str, Any]] = []

    for model_id in FREE_VISION_CHAT:
        data.append(_model(model_id, inputs=["text", "image"], outputs=["text"], free=True))

    for model_id in FREE_IMAGE_NOT_CHAT:
        kind = "embedding" if "embed" in model_id else "rerank"
        data.append(_model(model_id, inputs=["text", "image"], outputs=[kind], free=True))

    # Free, but text only -- cannot see a product photo.
    data.append(_model("deepseek/deepseek-v4:free", inputs=["text"], outputs=["text"], free=True))

    # Vision capable, but paid. Qwen3-VL was free in July 2026 and is not any
    # more: exactly the churn the registry exists to absorb.
    data.append(
        _model(
            "qwen/qwen3-vl-235b-a22b-instruct",
            inputs=["text", "image"],
            outputs=["text"],
            free=False,
        )
    )
    data.append(
        _model("anthropic/claude-opus-5", inputs=["text", "image"], outputs=["text"], free=False)
    )

    return {"data": data}
