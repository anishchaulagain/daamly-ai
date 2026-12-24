"""Turning settings into a provider and the models to ask.

Everything a deployment can get wrong about its model configuration is
caught here, once, at boot, and turned into one sentence naming the setting
to fix. The clients carry that sentence and raise it on first use, so the
service still starts and serves stored scans while saying exactly why new
ones cannot run.
"""

from __future__ import annotations

from dataclasses import dataclass

from bhau.core.settings import Settings

from .anthropic_provider import AnthropicProvider
from .openai_provider import OpenAIProvider
from .types import LLMProvider

# The default when Anthropic is chosen and no model is named. OpenAI and
# gateways get no default: a gateway can route to hundreds of models, and
# guessing one picks somebody else's price for them.
DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"


@dataclass(frozen=True, slots=True)
class ModelSetup:
    provider: LLMProvider | None
    vision_model: str = ""
    text_model: str = ""
    problem: str | None = None
    """Why ``provider`` is ``None``. Shown to the user when a scan needs a
    model, so it names the environment variable to set."""

    @property
    def available(self) -> bool:
        return self.provider is not None


def build_model_setup(settings: Settings) -> ModelSetup:
    """The configured provider and models, or the reason there are none."""
    kind = settings.llm_provider

    if not kind:
        return ModelSetup(
            provider=None,
            problem=(
                "No model provider is configured. Set BHAU_LLM_PROVIDER "
                "(anthropic, openai or gateway) and BHAU_LLM_API_KEY."
            ),
        )

    if not settings.llm_api_key:
        return ModelSetup(
            provider=None, problem=f"BHAU_LLM_API_KEY is not set for the {kind} provider."
        )

    if kind == "gateway" and not settings.llm_base_url:
        return ModelSetup(
            provider=None,
            problem="BHAU_LLM_BASE_URL is required for a gateway, e.g. https://openrouter.ai/api/v1.",
        )

    default = DEFAULT_ANTHROPIC_MODEL if kind == "anthropic" else ""
    vision_model = settings.vision_model or default
    text_model = settings.text_model or default

    missing = [
        name
        for name, value in (("BHAU_VISION_MODEL", vision_model), ("BHAU_TEXT_MODEL", text_model))
        if not value
    ]
    if missing:
        return ModelSetup(
            provider=None,
            problem=f"Set {' and '.join(missing)}: the {kind} provider has no default model.",
        )

    provider: LLMProvider
    if kind == "anthropic":
        provider = AnthropicProvider(
            settings.llm_api_key,
            base_url=settings.llm_base_url or None,
            effort=settings.llm_effort or None,
            timeout=settings.llm_timeout_seconds,
        )
    else:
        provider = OpenAIProvider(
            settings.llm_api_key,
            name=kind,
            base_url=settings.llm_base_url or None,
            json_mode="schema" if kind == "openai" else "object",
            timeout=settings.llm_timeout_seconds,
        )

    return ModelSetup(provider=provider, vision_model=vision_model, text_model=text_model)
