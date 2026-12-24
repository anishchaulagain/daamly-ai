"""Model providers: one interface, three ways to answer it.

``LLMProvider`` is what the vision, reader and verdict clients call.
``AnthropicProvider`` and ``OpenAIProvider`` implement it, the latter also
serving any OpenAI-compatible gateway, and ``build_model_setup`` picks one
from the environment.
"""

from .types import (
    ImagePart,
    LLMAuthError,
    LLMError,
    LLMOutputError,
    LLMProvider,
    LLMRefusalError,
    LLMRequest,
    LLMRequestError,
    LLMResult,
    LLMUnavailableError,
    TextPart,
    TokenUsage,
)

__all__ = [
    "ImagePart",
    "LLMAuthError",
    "LLMError",
    "LLMOutputError",
    "LLMProvider",
    "LLMRefusalError",
    "LLMRequest",
    "LLMRequestError",
    "LLMResult",
    "LLMUnavailableError",
    "TextPart",
    "TokenUsage",
]
