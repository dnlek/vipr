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


def test_change_type_addenda_per_type_deduped():
    from orchestrator.review_planner import CHANGE_TYPE_ADDENDA, change_type_addenda

    for t, text in CHANGE_TYPE_ADDENDA.items():
        plan = {"priority_files": [{"path": "x", "change_type": t}]}
        assert change_type_addenda(plan) == f"\n\n{text}"
    two = {"priority_files": [
        {"path": "a", "change_type": "test"},
        {"path": "b", "change_type": "test"},
    ]}
    assert change_type_addenda(two).count(CHANGE_TYPE_ADDENDA["test"]) == 1


def test_unknown_change_type_gives_none():
    from orchestrator.review_planner import change_type_addenda

    plan = {"priority_files": [{"path": "a", "change_type": "docs"}, "b.py", {"path": "c"}]}
    assert change_type_addenda(plan) == ""
    assert change_type_addenda(None) == ""


def test_dict_priority_files_kept():
    f = {"path": "a.sql", "change_type": "migration"}
    plan = {"perspectives": ["qa"], "priority_files": [f, 3], "focus_notes": ""}
    assert _run(lambda *a, **k: plan)["priority_files"] == [f]


def test_planner_passes_schema():
    from orchestrator.review_planner import PLAN_SCHEMA

    seen = {}

    def stub(*a, **k):
        seen.update(k)
        return {"perspectives": ["qa"]}

    _run(stub)
    assert seen["schema"] is PLAN_SCHEMA
