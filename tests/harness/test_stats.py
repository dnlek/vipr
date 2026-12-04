import json
import time

import pytest

from orchestrator.harness import store
from orchestrator.harness.stats import stats
from vipr.cli import main


def _call(task, attempt, model, cost, est, arm="a", kind="summary", ts=None):
    conn = store._connect(store.resolve_path(None))
    with conn:
        conn.execute(
            "INSERT INTO calls(ts, task_id, kind, attempt, arm, model, cost_usd, estimate_usd)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (ts or time.time(), task, kind, attempt, arm, model, cost, est),
        )


def _seed():
    _call("t1", 1, "m/x", 1.0, 0.5)  # err 0.5
    _call("t2", 1, "m/x", 2.0, 3.0)  # err -0.5
    _call("t3", 1, "m/x", 3.0, None)  # no estimate: skipped
    _call("t4", 1, "m/x", 0.0, 1.0)  # zero cost: skipped
    _call("t5", 1, "m/y", 4.0, 4.0, arm="b")  # no outcome
    _call("old", 1, "m/x", 100.0, 1.0, ts=time.time() - 90 * 86400)
    store.record_outcome(None, "t1", 1, True, [])
    store.record_outcome(None, "t2", 1, False, ["bad"])
    store.record_outcome(None, "t3", 1, True, [])
    store.record_outcome(None, "t1", 2, False, [])  # other attempt: no join


def test_stats_by_model_exact():
    _seed()
    rows = {r["model"]: r for r in stats(None, days=30, by="model")}
    x = rows["m/x"]
    assert x["calls"] == 4
    assert x["pass_rate"] == pytest.approx(2 / 3)
    assert (x["outcomes"], x["wins"]) == (3, 2)
    assert x["cost_p50"] == pytest.approx(1.5)
    assert x["cost_p90"] == pytest.approx(2.7)
    assert x["total_cost"] == pytest.approx(6.0)
    assert x["cost_per_accepted"] == pytest.approx(3.0)
    assert x["estimate_error"] == pytest.approx(0.0)


def test_model_without_outcomes_has_null_pass_rate():
    _seed()
    y = {r["model"]: r for r in stats(None, by="model")}["m/y"]
    assert y["pass_rate"] is None
    assert y["cost_per_accepted"] is None
    assert y["estimate_error"] == pytest.approx(0.0)


def test_stats_by_arm():
    _seed()
    assert {r["arm"] for r in stats(None, by="arm")} == {"a", "b"}


def test_cli_json_and_table(capsys):
    _seed()
    main(["stats", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert {r["model"] for r in data} == {"m/x", "m/y"}
    main(["stats"])
    out = capsys.readouterr().out
    assert "m/x" in out and "pass_rate" in out and "-" in out
