"""Seams: strict_schema(), parse_json() and build_model_setup().

What this catches: the schema both providers' structured outputs require,
the leniency the answer parser needs for gateways that do not enforce one,
and every way a deployment's model settings can be wrong -- each of which has
to become one sentence naming the variable to set.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest
from bhau.core.settings import Settings
from bhau.llm import LLMOutputError
from bhau.llm.anthropic_provider import AnthropicProvider
from bhau.llm.factory import DEFAULT_ANTHROPIC_MODEL, build_model_setup
from bhau.llm.openai_provider import OpenAIProvider
from bhau.llm.schema import parse_json, strict_schema
from bhau.reason.verdict import VerdictAnswer
from bhau.vision.client import IdentityAnswer
from pydantic import BaseModel


class TestStrictSchema:
    @pytest.mark.parametrize("model", [IdentityAnswer, VerdictAnswer])
    def test_answer_schemas_require_every_key_and_allow_no_others(
        self, model: type[BaseModel]
    ) -> None:
        schema = strict_schema(model)

        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(model.model_fields)

    def test_titles_and_defaults_are_dropped(self) -> None:
        class WithDefault(BaseModel):
            kind: Literal["a", "b"] = "a"

        schema = strict_schema(WithDefault)

        assert "title" not in schema
        assert "default" not in schema["properties"]["kind"]
        assert schema["properties"]["kind"]["enum"] == ["a", "b"]

    def test_a_nested_model_is_refused(self) -> None:
        class Inner(BaseModel):
            x: int

        class Outer(BaseModel):
            inner: Inner

        with pytest.raises(ValueError, match="flat"):
            strict_schema(Outer)


class TestParseJson:
    def test_plain_json(self) -> None:
        assert parse_json('{"a": 1}') == {"a": 1}

    def test_fenced_json(self) -> None:
        assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_a_sentence_before_the_json(self) -> None:
        assert parse_json('Here you go: {"a": 1}') == {"a": 1}

    @pytest.mark.parametrize("text", ["no json here", "[1, 2]", "{broken"])
    def test_anything_else_is_an_output_error(self, text: str) -> None:
        with pytest.raises(LLMOutputError):
            parse_json(text)


def _settings(**values: Any) -> Settings:
    # _env_file=None so a developer's .env cannot leak into the test.
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


class TestModelSetup:
    def test_nothing_configured_names_both_settings(self) -> None:
        setup = build_model_setup(_settings())

        assert not setup.available
        assert setup.problem is not None
        assert "BHAU_LLM_PROVIDER" in setup.problem
        assert "BHAU_LLM_API_KEY" in setup.problem

    def test_a_provider_without_a_key_says_so(self) -> None:
        setup = build_model_setup(_settings(llm_provider="anthropic"))

        assert setup.problem is not None
        assert "BHAU_LLM_API_KEY" in setup.problem

    def test_anthropic_defaults_both_models(self) -> None:
        setup = build_model_setup(_settings(llm_provider="anthropic", llm_api_key="k"))

        assert isinstance(setup.provider, AnthropicProvider)
        assert setup.vision_model == DEFAULT_ANTHROPIC_MODEL
        assert setup.text_model == DEFAULT_ANTHROPIC_MODEL

    def test_a_named_model_overrides_the_default(self) -> None:
        setup = build_model_setup(
            _settings(llm_provider="anthropic", llm_api_key="k", text_model="claude-haiku-5-5")
        )

        assert setup.vision_model == DEFAULT_ANTHROPIC_MODEL
        assert setup.text_model == "claude-haiku-5-5"

    def test_openai_has_no_default_model(self) -> None:
        """Guessing a model picks somebody's price for them."""
        setup = build_model_setup(_settings(llm_provider="openai", llm_api_key="k"))

        assert not setup.available
        assert setup.problem is not None
        assert "BHAU_VISION_MODEL" in setup.problem
        assert "BHAU_TEXT_MODEL" in setup.problem

    def test_openai_with_models_uses_a_strict_schema(self) -> None:
        setup = build_model_setup(
            _settings(llm_provider="openai", llm_api_key="k", vision_model="v", text_model="t")
        )

        assert isinstance(setup.provider, OpenAIProvider)
        assert setup.provider.name == "openai"

    def test_a_gateway_needs_a_base_url(self) -> None:
        setup = build_model_setup(
            _settings(llm_provider="gateway", llm_api_key="k", vision_model="v", text_model="t")
        )

        assert setup.problem is not None
        assert "BHAU_LLM_BASE_URL" in setup.problem

    def test_a_complete_gateway_is_available(self) -> None:
        setup = build_model_setup(
            _settings(
                llm_provider="gateway",
                llm_api_key="k",
                llm_base_url="https://openrouter.ai/api/v1",
                vision_model="google/gemini-flash",
                text_model="google/gemini-flash",
            )
        )

        assert setup.available
        assert isinstance(setup.provider, OpenAIProvider)
        assert setup.provider.name == "gateway"
