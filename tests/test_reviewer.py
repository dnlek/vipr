from orchestrator import reviewer

PERSPECTIVES = [
    {"name": "a", "role": "A", "focus": "fa"},
    {"name": "b", "role": "B", "focus": "fb"},
    {"name": "c", "role": "C", "focus": "fc"},
]
TASK = {"id": 1, "title": "t"}


def _stub(monkeypatch):
    calls = []

    def fake(diff, task, perspective, cycle, cfg, review_plan=None):
        calls.append((perspective["name"], review_plan))
        return {"perspective": perspective["name"], "score": 8, "verdict": "approve"}

    monkeypatch.setattr(reviewer, "run_review", fake)
    monkeypatch.setattr(reviewer, "classify_diff", lambda diff: list(PERSPECTIVES))
    return calls


def test_none_plan_runs_all(monkeypatch):
    calls = _stub(monkeypatch)
    out = reviewer.run_all_reviews("d", TASK, 1, {})
    assert sorted(c[0] for c in calls) == ["a", "b", "c"]
    assert len(out) == 3
    assert all(c[1] is None for c in calls)


def test_plan_runs_only_planned(monkeypatch):
    calls = _stub(monkeypatch)
    plan = {"perspectives": ["a", "c"], "priority_files": ["x.py"], "focus_notes": {"a": "n"}}
    out = reviewer.run_all_reviews("d", TASK, 1, {}, review_plan=plan)
    assert sorted(c[0] for c in calls) == ["a", "c"]
    assert [r["perspective"] for r in out] == ["a", "c"]
    assert all(c[1] is plan for c in calls)


def test_plan_with_no_matching_perspective_falls_back_to_all(monkeypatch):
    calls = _stub(monkeypatch)
    plan = {"perspectives": ["zzz"], "priority_files": [], "focus_notes": ""}
    reviewer.run_all_reviews("d", TASK, 1, {}, review_plan=plan)
    assert len(calls) == 3


def test_run_review_applies_focus_note_and_priority_files(monkeypatch):
    seen = {}

    def fake_chat(messages, **kw):
        seen["msgs"] = messages
        return '{"score": 9, "verdict": "approve", "action_items": []}'

    monkeypatch.setattr(reviewer, "ollama_chat", fake_chat)
    monkeypatch.setattr(reviewer, "doc_retrieve", lambda q: "")
    monkeypatch.setattr(reviewer, "run_playwright_screenshots", lambda *a: [])
    monkeypatch.setattr(reviewer.config, "AGENT_TOOLS_ENABLED", False)
    plan = {"perspectives": ["a"], "priority_files": ["x.py"], "focus_notes": {"a": "WATCHFOR"}}
    reviewer.run_review("d", TASK, PERSPECTIVES[0], 1, {}, review_plan=plan)
    assert "WATCHFOR" in seen["msgs"][0]["content"]
    assert "x.py" in seen["msgs"][1]["content"]

    reviewer.run_review("d", TASK, PERSPECTIVES[1], 1, {}, review_plan=plan)
    assert "WATCHFOR" not in seen["msgs"][0]["content"]
