"""Reading OpenRouter's model catalog and choosing what to send photos to.

Free model availability churns constantly. Qwen3-VL was free on OpenRouter in
July 2026 and is not any more. A hardcoded model ID is therefore a latent
outage: it works until the day it silently stops being free, and then every
upload fails.

So nothing here is hardcoded. The live catalog is filtered at runtime for
models that are free *and* can actually do the job, ranked against a
preference list that is advisory rather than binding.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# Preference order used when the caller does not supply one.
#
# These are known-good free vision models as of December 2026. The list is
# advisory: anything free and capable is usable, these are simply tried first.
# Entries that have since gone paid are skipped automatically.
DEFAULT_PREFERENCES: tuple[str, ...] = (
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "meta/muse-ember-1.1:free",
)


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """One entry from the OpenRouter catalog."""

    id: str
    input_modalities: frozenset[str]
    output_modalities: frozenset[str]
    is_free: bool
    context_length: int | None = None

    @property
    def accepts_images(self) -> bool:
        return "image" in self.input_modalities

    @property
    def emits_text(self) -> bool:
        """Whether this model answers in text.

        Not every image-capable model is a chat model. OpenRouter's free tier
        includes embedding and reranking models that accept image input but
        return vectors and scores. Sending them a product identification prompt
        fails at runtime, so capability is judged on output, not input.

        Text *only*, not text among others. Seen live: Google's Lyria music
        models accept images, output text and audio, and are priced at zero
        -- so "outputs text" admitted a song generator as the first-choice
        vision model, and it refused the request because it insists on
        producing audio. A model that also outputs audio or images is a
        generator, not something that answers a question about a photo.
        """
        return self.output_modalities == frozenset({"text"})

    @property
    def can_identify_products(self) -> bool:
        return self.is_free and self.accepts_images and self.emits_text

    @property
    def can_explain_prices(self) -> bool:
        """Whether this model can write the Stage 6 verdict.

        Text in, text out. Image input is not required and not
        penalised -- a vision model answers a text prompt perfectly
        well, and on a tier with eleven free models, excluding half
        of them would mean failing whenever the other half is busy.
        """
        return self.is_free and self.emits_text


def _is_free(entry: dict[str, Any]) -> bool:
    """Whether a catalog entry costs nothing to call.

    Two independent signals, because either alone has a blind spot: the
    ``:free`` suffix is OpenRouter's convention but not guaranteed, and zero
    pricing is authoritative but occasionally absent from a payload.
    """
    if entry.get("id", "").endswith(":free"):
        return True

    pricing = entry.get("pricing")
    if not isinstance(pricing, dict):
        return False

    chargeable = ("prompt", "completion")
    try:
        values = [float(pricing[key]) for key in chargeable if key in pricing]
    except (TypeError, ValueError):
        return False

    return bool(values) and all(value == 0 for value in values)


def parse_catalog(payload: dict[str, Any]) -> list[ModelInfo]:
    """Parse an OpenRouter ``/api/v1/models`` response.

    Entries that cannot be understood are skipped rather than raising. This is
    a third-party payload that will eventually contain something unexpected,
    and one malformed entry must not take down the whole stage.
    """
    models: list[ModelInfo] = []

    for entry in payload.get("data", []):
        if not isinstance(entry, dict):
            continue

        model_id = entry.get("id")
        architecture = entry.get("architecture")

        if not isinstance(model_id, str) or not isinstance(architecture, dict):
            logger.debug("skipping unreadable catalog entry: %r", entry)
            continue

        models.append(
            ModelInfo(
                id=model_id,
                input_modalities=frozenset(architecture.get("input_modalities") or ()),
                output_modalities=frozenset(architecture.get("output_modalities") or ()),
                is_free=_is_free(entry),
                context_length=entry.get("context_length"),
            )
        )

    return models


def select_text_models(
    models: Iterable[ModelInfo],
    preferences: Sequence[str] = (),
) -> list[str]:
    """Rank the models worth asking to explain a price table."""
    capable = {model.id for model in models if model.can_explain_prices}

    ranked = [model_id for model_id in preferences if model_id in capable]
    ranked.extend(sorted(capable - set(ranked)))

    return ranked


def select_vision_models(
    models: Iterable[ModelInfo],
    preferences: Sequence[str] = DEFAULT_PREFERENCES,
) -> list[str]:
    """Rank the models worth sending a product photo to, best first.

    Preferred models come first in the order given. Everything else capable
    follows, because an unfamiliar free vision model is a worse choice than a
    known one but a far better one than having nothing to call.
    """
    capable = {model.id for model in models if model.can_identify_products}

    ranked = [model_id for model_id in preferences if model_id in capable]
    ranked.extend(sorted(capable - set(ranked)))

    return ranked
