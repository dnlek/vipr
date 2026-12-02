import json

import pytest

from orchestrator import config, pipeline, pr_resume

PLAN = {"perspectives": ["security"], "priority_files": ["a.py"], "focus_notes": "n"}
REVIEWS = [{"perspective": "security", "score": 8, "verdict": "approve"}]


@pytest.fixture
def calls(monkeypatch, tmp_path):
    rec = {"plan": 0, "review_plan": "unset"}

    def fake_plan(diff, task, repo_map, cfg):
        rec["plan"] += 1
        return PLAN

    def fake_reviews(diff, task, cycle, cfg, review_plan=None):
        rec["review_plan"] = review_plan
        return REVIEWS

    for mod in (pipeline, pr_resume):
        monkeypatch.setattr(mod, "plan_reviews", fake_plan)
        monkeypatch.setattr(mod, "run_all_reviews", fake_reviews)
        monkeypatch.setattr(mod, "build_repo_map", lambda wd: "MAP")
        monkeypatch.setattr(mod, "get_diff", lambda base: "diff")
    monkeypatch.setattr(config, "WORK_DIR", tmp_path)
    monkeypatch.setattr(config, "REVIEWS_DIR", tmp_path / "reviews")
    monkeypatch.setattr(config, "GIT_ENABLED", False)
    monkeypatch.setattr(config, "MAX_CYCLES", 1)
    monkeypatch.setattr(config, "CYCLE_TOOLS", [])
    monkeypatch.setattr(config, "PLAN_ENABLED", False)
    impl = {"summary": "s", "new_files": [{"path": "x.txt", "content": "x"}]}
    monkeypatch.setattr(pipeline, "implement", lambda *a, **k: impl)
    monkeypatch.setattr(pipeline, "github_configured", lambda: False)
    return rec


TASK = {"id": "t1", "title": "T", "description": "d", "files": []}


@pytest.mark.parametrize("on", [True, False])
def test_run_task(calls, monkeypatch, tmp_path, on):
    monkeypatch.setattr(config, "REVIEW_PLAN_ENABLED", on)
    pipeline.run_task(TASK, "main")
    summary = json.loads((tmp_path / "reviews/t1/cycle-1/summary.json").read_text())
    if on:
        assert calls["plan"] == 1 and calls["review_plan"] == PLAN
        assert summary["review_plan"] == PLAN
    else:
        assert calls["plan"] == 0 and calls["review_plan"] is None
        assert "review_plan" not in summary


@pytest.mark.parametrize("on", [True, False])
def test_resume_pr(calls, monkeypatch, on):
    monkeypatch.setattr(config, "REVIEW_PLAN_ENABLED", on)
    ok = type("R", (), {"returncode": 0, "stdout": ""})()
    monkeypatch.setattr(pr_resume, "_run", lambda *a, **k: ok)
    monkeypatch.setattr(pr_resume, "gh_fetch_human_comments", lambda n: "")
    monkeypatch.setattr(pr_resume, "apply_fixes", lambda *a, **k: {})
    monkeypatch.setattr(pr_resume, "commit_all", lambda m: "sha")
    monkeypatch.setattr(pr_resume, "gh_push_branch", lambda b: None)
    monkeypatch.setattr(pr_resume, "gh_post_comment", lambda *a: None)
    pr_resume._resume_pr_fix_cycle(
        {"headRefName": "task/t1", "number": 1, "title": "T", "body": "d"}, "main"
    )
    if on:
        assert calls["plan"] == 1 and calls["review_plan"] == PLAN
    else:
        assert calls["plan"] == 0 and calls["review_plan"] is None
