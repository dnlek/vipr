"""Tests for per-role LLM resolution."""

import unittest

from orchestrator import config
from orchestrator.llm_roles import (
    REASONING_HINT,
    apply_llm_config_section,
    parse_prefixed_model,
    prompt_variant,
    resolve_effective_llm,
)


class TestLlmRoles(unittest.TestCase):
    def tearDown(self) -> None:
        config.LLM_PROVIDER = config.DEFAULT_LLM_PROVIDER
        config.MODEL = config.DEFAULT_MODEL
        config.PLAN_MODEL = ""
        config.PLAN_LLM_PROVIDER = ""
        config.LLM_API_KEYS = {}
        config.LLM_ROLE_OVERRIDES = {}

    def test_resolve_explicit_model_wins(self) -> None:
        config.LLM_PROVIDER = "ollama"
        config.MODEL = "m-default"
        config.LLM_ROLE_OVERRIDES = {"planner": {"provider": "openai", "model": "from-role"}}
        p, m = resolve_effective_llm("planner", "explicit-model")
        self.assertEqual(p, "openai")
        self.assertEqual(m, "explicit-model")

    def test_role_model_when_no_explicit(self) -> None:
        config.LLM_PROVIDER = "ollama"
        config.MODEL = "m-default"
        config.PLAN_MODEL = ""
        config.LLM_ROLE_OVERRIDES = {"implement": {"provider": "anthropic", "model": "claude-x"}}
        p, m = resolve_effective_llm("implement", None)
        self.assertEqual(p, "anthropic")
        self.assertEqual(m, "claude-x")

    def test_planner_falls_back_to_plan_model(self) -> None:
        config.LLM_PROVIDER = "ollama"
        config.MODEL = "m-default"
        config.PLAN_MODEL = "plan-m"
        config.LLM_ROLE_OVERRIDES = {}
        p, m = resolve_effective_llm("planner", None)
        self.assertEqual(p, "ollama")
        self.assertEqual(m, "plan-m")

    def test_apply_api_keys(self) -> None:
        apply_llm_config_section(
            {
                "provider": "openai",
                "api_keys": {"openai": "sk-test", "anthropic": "sk-ant"},
            }
        )
        self.assertEqual(config.LLM_API_KEYS.get("openai"), "sk-test")
        self.assertEqual(config.LLM_PROVIDER, "openai")


class TestParsePrefixedModel(unittest.TestCase):
    def test_google_gemini(self) -> None:
        p, m = parse_prefixed_model("google:gemini-1.5-flash")
        self.assertEqual(p, "google")
        self.assertEqual(m, "gemini-1.5-flash")

    def test_ollama_tag_with_colons(self) -> None:
        p, m = parse_prefixed_model("ollama:qwen3.6:35b-q8_0")
        self.assertEqual(p, "ollama")
        self.assertEqual(m, "qwen3.6:35b-q8_0")

    def test_unknown_prefix_passthrough(self) -> None:
        p, m = parse_prefixed_model("qwen:7b")
        self.assertIsNone(p)
        self.assertEqual(m, "qwen:7b")

    def test_planner_uses_plan_llm_provider(self) -> None:
        config.LLM_PROVIDER = "ollama"
        config.MODEL = "default-m"
        config.PLAN_MODEL = "plan-m"
        config.PLAN_LLM_PROVIDER = "google"
        config.LLM_ROLE_OVERRIDES = {}
        p, m = resolve_effective_llm("planner", None)
        self.assertEqual(p, "google")
        self.assertEqual(m, "plan-m")


class TestModelsAlias(unittest.TestCase):
    def tearDown(self) -> None:
        config.LLM_ROLE_OVERRIDES = {}

    def test_models_alias_resolves(self) -> None:
        apply_llm_config_section({}, models={"implement": "x"})
        self.assertEqual(config.LLM_ROLE_OVERRIDES["implement"]["model"], "x")

    def test_llm_roles_resolves(self) -> None:
        apply_llm_config_section({"roles": {"implement": {"model": "x"}}})
        self.assertEqual(config.LLM_ROLE_OVERRIDES["implement"]["model"], "x")

    def test_llm_roles_wins_over_models(self) -> None:
        apply_llm_config_section(
            {"roles": {"implement": {"model": "x"}}}, models={"implement": "y"}
        )
        self.assertEqual(config.LLM_ROLE_OVERRIDES["implement"]["model"], "x")

    def test_models_plan_maps_to_planner(self) -> None:
        apply_llm_config_section({}, models={"plan": "openai:p"})
        self.assertEqual(config.LLM_ROLE_OVERRIDES["planner"], {"provider": "openai", "model": "p"})


class TestPromptVariant(unittest.TestCase):
    def test_reasoning_ids(self) -> None:
        for mid in ("qwq:32b", "deepseek-r1:14b", "claude-x-thinking"):
            self.assertEqual(prompt_variant(mid), "reasoning")

    def test_default_ids(self) -> None:
        self.assertEqual(prompt_variant("qwen2.5-coder:7b"), "default")
        self.assertEqual(prompt_variant(""), "default")

    def test_hint_mentions_think(self) -> None:
        self.assertIn("<think>", REASONING_HINT)
