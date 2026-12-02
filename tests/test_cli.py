"""review_plan switch: ``--no-review-plan`` and ``[review] plan_enabled``."""

from pathlib import Path

import pytest

from vipr.cli import parse_orchestrator_args


@pytest.fixture(autouse=True)
def _no_user_config(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestrator.config.user_vipr_config_path", lambda: tmp_path / "none.toml")


def _parse(work: Path, *extra: str):
    return parse_orchestrator_args(["--work-dir", str(work), *extra])


def test_default_true(tmp_path):
    assert _parse(tmp_path).review_plan is True


def test_flag_disables(tmp_path):
    assert _parse(tmp_path, "--no-review-plan").review_plan is False


def test_toml_disables(tmp_path):
    (tmp_path / ".vipr.toml").write_text("[review]\nplan_enabled = false\n")
    assert _parse(tmp_path).review_plan is False


def test_toml_true_flag_wins(tmp_path):
    (tmp_path / ".vipr.toml").write_text("[review]\nplan_enabled = true\n")
    assert _parse(tmp_path).review_plan is True
    assert _parse(tmp_path, "--no-review-plan").review_plan is False


def test_max_usd_flag(tmp_path):
    assert _parse(tmp_path).max_usd is None
    assert _parse(tmp_path, "--max-usd", "1.5").max_usd == 1.5


def test_json_flag(tmp_path):
    assert _parse(tmp_path).json_output is False
    assert _parse(tmp_path, "--json").json_output is True


def test_json_run_stdout_is_ndjson(tmp_path, monkeypatch, capsys):
    import json

    import orchestrator.__main__ as om
    from orchestrator import usage
    from vipr.cli import main

    def fake_run_task(task, base_branch, pr_base=None):
        usage.emit(
            usage.UsageEvent("stub", "m", None, "t", 1, 2, 0, 0.01, 5, "ok")
        )
        print("stray")  # would corrupt NDJSON if not routed to stderr
        return {
            "task_id": task["id"],
            "task_title": task["title"],
            "status": "approved",
            "good_to_go": True,
        }

    monkeypatch.setattr(om, "run_task", fake_run_task)
    monkeypatch.setattr(om, "run_preflight_checks", lambda need_gh: None)
    tasks = tmp_path / "tasks.json"
    tasks.write_text(json.dumps([{"id": "t1", "title": "T", "description": "d"}]))
    try:
        main(
            ["--work-dir", str(tmp_path), "--tasks", str(tasks), "--json", "--no-check",
             "--no-git", "--no-gh", "--no-detect", "--no-index", "--no-plan"]
        )
    finally:
        usage.set_sink(None)
        usage.reset()
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines()]
    types = [line["type"] for line in lines]
    assert types.count("usage") >= 1
    assert types.count("result") == 1
    assert lines[0]["provider"] == "stub"
    assert next(x for x in lines if x["type"] == "result")["task_id"] == "t1"
