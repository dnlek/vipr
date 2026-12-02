import json

import pytest

from orchestrator.engine import Engine
from orchestrator.sources import (
    GitHubIssuesSource,
    InlineSource,
    JsonFileSource,
    TaskSourceError,
    filter_only,
)
from orchestrator.state import FileRunStateStore


class FakeState:
    def __init__(self):
        self.summaries = []

    def write_run_summary(self, results):
        self.summaries.append(results)


def _ok(task, base, pr_base):
    return {
        "task_id": task["id"],
        "task_title": task["title"],
        "status": "ok",
        "good_to_go": True,
        "cycles_completed": 1,
        "final_score": 9.0,
        "avg_scores_per_cycle": [9.0],
    }


def test_engine_runs_tasks_in_order_and_records_summary():
    seen = []

    def runner(task, base, pr_base):
        seen.append((task["id"], base, pr_base))
        return _ok(task, base, pr_base)

    state = FakeState()
    results = Engine(run_task=runner, state=state).run(
        [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "main", "dev"
    )

    assert seen == [("a", "main", "dev"), ("b", "main", "dev")]
    assert [r["task_id"] for r in results] == ["a", "b"]
    assert state.summaries == [results]


def test_engine_records_crash_and_continues():
    def runner(task, base, pr_base):
        if task["id"] == "a":
            raise RuntimeError("boom")
        return _ok(task, base, pr_base)

    results = Engine(run_task=runner, state=FakeState()).run(
        [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "main"
    )

    assert [r["status"] for r in results] == ["error", "ok"]
    assert results[0]["good_to_go"] is False


def test_engine_interrupt_marks_task_and_stops():
    ran = []

    def runner(task, base, pr_base):
        ran.append(task["id"])
        if task["id"] == "a":
            raise KeyboardInterrupt
        return _ok(task, base, pr_base)

    results = Engine(run_task=runner, state=FakeState()).run(
        [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}], "main"
    )

    assert ran == ["a"]
    assert [r["status"] for r in results] == ["interrupted"]


def test_file_run_state_store_writes_summary(tmp_path):
    reviews = tmp_path / "reviews"
    FileRunStateStore(reviews).write_run_summary([{"task_id": "a"}])

    data = json.loads((reviews / "run_summary.json").read_text())
    assert data["tasks"] == [{"task_id": "a"}]
    assert "timestamp" in data


def test_inline_source_assigns_local_ids():
    tasks = InlineSource(["first", "second"]).load()
    assert [t["id"] for t in tasks] == ["local__0", "local__1"]
    assert tasks[0]["description"] == "first"


def test_json_source_loads_and_validates(tmp_path):
    good = tmp_path / "ok.json"
    good.write_text(json.dumps([{"id": "1", "title": "t", "description": "d"}]))
    assert JsonFileSource(good).load()[0]["id"] == "1"

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"id": "1", "title": "t"}]))
    with pytest.raises(TaskSourceError, match="description"):
        JsonFileSource(bad).load()


def test_json_source_missing_file(tmp_path):
    with pytest.raises(TaskSourceError, match="not found"):
        JsonFileSource(tmp_path / "nope.json").load()


def test_github_source_sorts_bugs_first_then_issue_number():
    issues = [
        {"id": "issue-3", "title": "c", "description": "", "_github_issue_number": 3},
        {"id": "issue-9", "title": "b", "description": "", "tags": ["bug"],
         "_github_issue_number": 9},
        {"id": "issue-1", "title": "a", "description": "", "_github_issue_number": 1},
    ]
    src = GitHubIssuesSource(["x"], "open", fetch=lambda **kw: list(issues))
    assert [t["id"] for t in src.load()] == ["issue-9", "issue-1", "issue-3"]


def test_github_source_empty_is_error():
    src = GitHubIssuesSource(None, "open", fetch=lambda **kw: [])
    with pytest.raises(TaskSourceError, match="No tasks"):
        src.load()


def test_filter_only_keeps_listed_ids():
    tasks = [{"id": "a"}, {"id": "b"}]
    assert filter_only(tasks, ["b"]) == [{"id": "b"}]
    assert filter_only(tasks, None) is tasks


def test_budget_exceeded_marks_task_and_rest_budget():
    from orchestrator.usage import BudgetExceeded

    calls = []

    def runner(task, base, pr_base):
        calls.append(task["id"])
        if task["id"] == "b":
            raise BudgetExceeded("cap")
        return _ok(task, base, pr_base)

    tasks = [{"id": i, "title": i.upper()} for i in "abc"]
    results = Engine(run_task=runner, state=FakeState()).run(tasks, "main")
    assert [r["status"] for r in results] == ["ok", "budget", "budget"]
    assert calls == ["a", "b"]
