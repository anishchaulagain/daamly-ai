"""Seam: select_vision_models().

What this catches: which models the pipeline is willing to send a product
photo to. Free model availability on OpenRouter churns constantly -- Qwen3-VL
was free in July 2026 and is not any more -- so this selection runs against the
live catalog at runtime instead of a hardcoded list.

What this misses: whether a selected model is actually any *good* at
identifying products. That is a quality question, not a capability one.
"""

from __future__ import annotations

from typing import Any

from bhau.vision.catalog import parse_catalog, select_vision_models

from .conftest import FREE_IMAGE_NOT_CHAT


def test_paid_models_are_never_selected(catalog: dict[str, Any]) -> None:
    selected = select_vision_models(parse_catalog(catalog))

    assert not any(m.startswith("qwen/qwen3-vl") for m in selected)
    assert not any(m.startswith("anthropic/") for m in selected)


def test_text_only_models_are_rejected(catalog: dict[str, Any]) -> None:
    """A model that cannot accept an image is useless here, free or not."""
    selected = select_vision_models(parse_catalog(catalog))

    assert "deepseek/deepseek-v4:free" not in selected


def test_embedding_and_rerank_models_are_rejected(catalog: dict[str, Any]) -> None:
    """The trap in this catalog.

    These are free and accept image input, so a filter written on input
    modality alone would select them -- and then every identification request
    would fail at runtime, because they return vectors and scores rather than
    text. Capability must be judged on what a model *outputs*.
    """
    selected = select_vision_models(parse_catalog(catalog))

    assert not set(selected) & set(FREE_IMAGE_NOT_CHAT)


def test_free_vision_chat_models_are_selected(catalog: dict[str, Any]) -> None:
    selected = select_vision_models(parse_catalog(catalog))

    assert "nvidia/nemotron-3.5-super-vl:free" in selected
    assert "google/gemma-4-31b-it:free" in selected


def test_preferred_models_come_first(catalog: dict[str, Any]) -> None:
    selected = select_vision_models(
        parse_catalog(catalog),
        preferences=["google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-super-vl:free"],
    )

    assert selected[:2] == [
        "google/gemma-4-31b-it:free",
        "nvidia/nemotron-3.5-super-vl:free",
    ]


def test_unpreferred_models_are_still_offered(catalog: dict[str, Any]) -> None:
    """A model nobody has heard of yet must still be usable.

    This is what keeps the system alive when every preferred model goes paid
    overnight: an unknown free vision model is a worse choice than a known one,
    but a far better one than failing.
    """
    selected = select_vision_models(
        parse_catalog(catalog), preferences=["google/gemma-4-31b-it:free"]
    )

    assert "meta/muse-ember-1.1:free" in selected
    assert len(selected) > 1


def test_preferences_that_are_no_longer_free_are_skipped(catalog: dict[str, Any]) -> None:
    """Naming a model that has since gone paid must not resurrect it."""
    selected = select_vision_models(
        parse_catalog(catalog), preferences=["qwen/qwen3-vl-235b-a22b-instruct"]
    )

    assert "qwen/qwen3-vl-235b-a22b-instruct" not in selected
    assert selected


def test_malformed_entries_do_not_break_parsing() -> None:
    """A third-party catalog will eventually contain something unexpected.

    One bad entry must not take down the whole stage.
    """
    models = parse_catalog(
        {
            "data": [
                {"id": "broken/no-architecture"},
                {"nonsense": True},
                {
                    "id": "good/model:free",
                    "architecture": {
                        "input_modalities": ["text", "image"],
                        "output_modalities": ["text"],
                    },
                    "pricing": {"prompt": "0", "completion": "0"},
                },
            ]
        }
    )

    assert [m.id for m in models] == ["good/model:free"]


def test_a_generator_that_also_outputs_text_is_not_a_vision_model() -> None:
    """Seen live: Google's Lyria music models take image input, output text
    *and audio*, and are priced at zero. "Outputs text" admitted one as the
    first-choice vision model, and it refused the request because it insists
    on producing audio. Text-only output is the requirement."""
    from bhau.vision.catalog import parse_catalog, select_vision_models

    payload = {
        "data": [
            {
                "id": "google/lyria-3-clip-preview",
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text", "audio"],
                },
                "pricing": {"prompt": "0", "completion": "0", "image": "0", "request": "0"},
            },
            {
                "id": "google/gemma-4-31b-it:free",
                "architecture": {
                    "input_modalities": ["image", "text"],
                    "output_modalities": ["text"],
                },
                "pricing": {"prompt": "0", "completion": "0", "image": "0", "request": "0"},
            },
        ]
    }

    assert select_vision_models(parse_catalog(payload), ()) == ["google/gemma-4-31b-it:free"]
