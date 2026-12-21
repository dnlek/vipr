import json

import pytest

from orchestrator.harness import stats, store
from vipr.pilot import bridge


@pytest.fixture(autouse=True)
def _tmp_db(monkeypatch, tmp_path):
    """Never write the real ~/.local/share/vipr/harness.db."""
    monkeypatch.setenv("VIPR_HARNESS_DB", str(tmp_path / "env.db"))


def _line(id, kind="fix", model="sonnet", result="shipped", **kw):
    return json.dumps({"id": id, "kind": kind, "model": model, "result": result, **kw}) + "\n"


def _root(tmp_path, text):
    root = tmp_path / "proj"
    (root / ".autopilot").mkdir(parents=True)
    (root / ".autopilot" / "outcomes.jsonl").write_text(text)
    return root


def test_sync_records_stats_and_is_idempotent(tmp_path):
    db = str(tmp_path / "h.db")
    root = _root(
        tmp_path,
        _line(1, cost=0.5) + _line(2, result="approved", rounds=1) + _line(3, result="blocked"),
    )
    assert bridge.sync(root, db) == 3
    [row] = stats.stats(db)
    assert (row["kind"], row["model"], row["outcomes"], row["wins"]) == ("fix", "sonnet", 3, 2)
    assert bridge.sync(root, db) == 0
    assert stats.stats(db)[0]["outcomes"] == 3
    with (root / ".autopilot" / "outcomes.jsonl").open("a") as f:
        f.write(_line(4))
    assert bridge.sync(root, db) == 1


def test_bad_and_incomplete_lines_skipped(tmp_path):
    db = str(tmp_path / "h.db")
    root = _root(tmp_path, "{not json\n" + json.dumps({"id": 9}) + "\n" + _line(1))
    assert bridge.sync(root, db) == 1  # first two skipped; no kind/model
    assert stats.stats(db)[0]["outcomes"] == 1


def test_partial_last_line_read_next_time(tmp_path):
    db = str(tmp_path / "h.db")
    full = _line(2)
    root = _root(tmp_path, _line(1) + full[:10])
    assert bridge.sync(root, db) == 1
    (root / ".autopilot" / "outcomes.jsonl").write_text(_line(1) + full)
    assert bridge.sync(root, db) == 1
    assert stats.stats(db)[0]["outcomes"] == 2


def test_failed_write_does_not_advance_offset(tmp_path, monkeypatch):
    db = str(tmp_path / "h.db")
    root = _root(tmp_path, _line(1) + _line(2))
    monkeypatch.setattr(store, "record_calls", lambda *a, **k: False)
    assert bridge.sync(root, db) == 0
    monkeypatch.undo()
    monkeypatch.setenv("VIPR_HARNESS_DB", str(tmp_path / "env.db"))
    assert bridge.sync(root, db) == 2
    assert stats.stats(db)[0]["outcomes"] == 2


def test_missing_file(tmp_path):
    assert bridge.sync(tmp_path, str(tmp_path / "h.db")) == 0
