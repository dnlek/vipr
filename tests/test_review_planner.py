from unittest.mock import patch

from orchestrator import config
from orchestrator.llm_roles import resolve_effective_llm
from orchestrator.review_planner import plan_reviews

ALL = [p["name"] for p in config.PERSPECTIVES]


def _run(stub):
    with patch("orchestrator.review_planner.ollama_chat_json", stub):
        return plan_reviews("diff", {"title": "t"}, "map", {})


def test_two_perspective_plan():
    plan = {"perspectives": ["security", "qa"], "priority_files": ["a.py"], "focus_notes": "n"}
    assert _run(lambda *a, **k: plan) == plan


def test_error_returns_all():
    def boom(*a, **k):
        raise RuntimeError("x")

    assert _run(boom)["perspectives"] == ALL


def test_unknown_perspective_returns_all():
    assert _run(lambda *a, **k: {"perspectives": ["security", "bogus"]})["perspectives"] == ALL


def test_role_falls_back_to_review_override():
    config.LLM_ROLE_OVERRIDES = {"review": {"model": "rev-m"}}
    try:
        assert resolve_effective_llm("review_planner", None)[1] == "rev-m"
    finally:
        config.LLM_ROLE_OVERRIDES = {}
