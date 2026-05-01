"""Tests for per-role LLM resolution."""

import unittest

from orchestrator import config
from orchestrator.llm_roles import apply_llm_config_section, resolve_effective_llm


class TestLlmRoles(unittest.TestCase):
    def tearDown(self) -> None:
        config.LLM_PROVIDER = config.DEFAULT_LLM_PROVIDER
        config.MODEL = config.DEFAULT_MODEL
        config.PLAN_MODEL = ""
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
