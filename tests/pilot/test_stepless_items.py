"""#206 a: an open item with no lettered steps is blocked and reported, not dropped."""

import re
import time

from vipr.pilot import view
from vipr.pilot.state import build_state

TODO = "# T\n\n1. [ ] **#1 — x** (S)\n\n2. [x] **#2 — done** (S)\n"
WHY = "no lettered steps (add a. …)"


def _state(tmp_path, todo=TODO):
    (tmp_path / "todo.md").write_text(todo)
    (tmp_path / ".autopilot").mkdir()
    return build_state(tmp_path, "2026-12-04", int(time.time()))


def test_stepless_open_item_is_blocked(tmp_path):
    st = _state(tmp_path)
    assert st["queue"] == []
    assert [(b["id"], b["why"]) for b in st["blocked"]] == [("#1", WHY)]


def test_stepless_item_named_in_hubline(tmp_path):
    st = _state(tmp_path)
    raw = view.hubline(tmp_path, int(time.time()), st=st, alive=True)
    line = re.sub(r"\033\[[0-9;]*m", "", raw)
    assert "no lettered steps" in line


def test_item_with_steps_not_reported(tmp_path):
    st = _state(tmp_path, "1. [ ] **#1 — x** (S)\n   a. [ ] **x** (S)\n")
    assert all(b["why"] != WHY for b in st["blocked"])
