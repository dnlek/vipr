# ruff: noqa: E501
"""Parity: state.sh and build_state() on the same fixture dirs; pct() on stale/live windows."""

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from vipr.pilot import state
from vipr.pilot.limits import pct, reset_in
from vipr.pilot.state import build_state

REPO = Path(__file__).resolve().parents[2]
SH = REPO / "claude-workflow/skills/autopilot/state.sh"

MAIN = """# todo
## Plan
1. [ ] **#1 — Thing** (M)
   a. [ ] **Runnable** (approved 2026-11-19) (S; sonnet): do it
   b. [ ] **Waiter** (S; sonnet; needs a): later
   c. [ ] **Gated** (S; needs user): deploy to Prod
   d. [~] **Reviewed** (S; sonnet): bad
   e. [x] **Done** (S)
## Review
1. [ ] check
- [x] checked
## Questions
- one?
"""
NEW = """## #11577 Pack
- [x] **a. Done one** (M; done 2026-11-19)
- [ ] **b5. Runnable** (S; sonnet)
- [ ] **c. Waiter** (S; sonnet; needs b5, d)
- [ ] **d. Gated** (S; needs user)
- [ ] **e. Topup** (M; sonnet; approved 2026-11-19: Daniel tops up OpenRouter, check limit_remaining first, stop if lower)
- [ ] **f. Met** (M; sonnet; approved 2026-11-19: Daniel tops up OpenRouter, check limit_remaining first, stop if lower; precondition met 2026-11-30)
- [ ] **g. Free** (S; sonnet; needs a top-up)
- [ ] **h. Plain** (S; sonnet; approved 2026-11-19; OpenRouter)
   - **(note) 1c. x**
## #2 Rules
- [ ] **a. Dated** (S; sonnet) run on or after 2026-12-01
- [ ] **b. Inl** (S; inline)
- [ ] **c. Hum** (S; sonnet; approved 2026-11-19) human step: owner posts
- [ ] **d. Plain** (S; sonnet)
- [-] **e. Dropped** (S)
"""


def fixture(d: Path, todo: str | None, full: bool = False) -> Path:
    a = d / ".autopilot"
    a.mkdir()
    if todo is not None:
        (d / "todo.md").write_text(todo)
    if full:
        (a / "commands").mkdir()
        (a / "gates").mkdir()
        (a / "commands/merge.md").touch()
        (a / "gates/g1.md").touch()
        (a / "STOP").touch()
        (a / "slots.json").write_text('[{"id":"#1 a","desc":"code-writer: x","since":1}]\n')
        (a / "log.md").write_text("l1\nl2\n")
        far = int(time.time()) + 10**6
        (a / "usage.json").write_text(
            json.dumps(
                {
                    "five_hour": {"utilization": 0.257, "resetsAt": far},
                    "seven_day": {"utilization": 0.5, "resetsAt": 1},
                }
            )
        )
        day = time.strftime("%F", time.gmtime())
        (a / "outcomes.jsonl").write_text(
            f'{{"ts":"{day}T01:00:00Z","id":"#0 z","result":"ok","score":7}}\n'
            '{"ts":"2000-01-01T00:00:00Z","id":"#0 old","result":"ok","score":1}\n'
        )
    return d


def bash(d: Path, today: str, env: dict | None = None) -> dict:
    e = {**os.environ, "STATE_TODAY": today, **(env or {})}
    r = subprocess.run(["bash", str(SH)], cwd=d, env=e, capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def norm(s: dict) -> dict:
    s = dict(s)
    s["tick"] = None
    return s


@pytest.mark.parametrize(
    "todo,full,today",
    [
        (MAIN, True, "2026-12-01"),
        (NEW, False, "2026-11-30"),
        (NEW, False, "2026-12-01"),
        (None, False, "2026-12-01"),
    ],
)
def test_parity(tmp_path, todo, full, today):
    fixture(tmp_path, todo, full)
    want = bash(tmp_path, today)
    got = build_state(tmp_path, today, int(time.time()))
    assert norm(got) == norm(want)
    assert set(got) >= {
        "slots",
        "running",
        "tick",
        "queue",
        "blocked",
        "review",
        "gates",
        "questions",
        "releases",
        "stop",
        "usage",
        "log",
    }


def test_main_values(tmp_path):
    fixture(tmp_path, MAIN, True)
    g = build_state(tmp_path, "2026-12-01", int(time.time()))
    assert g["queue"] == [{"id": "#1 a", "name": "Runnable", "meta": "approved 2026-11-19"}]
    assert [(b["id"], b["why"]) for b in g["blocked"]] == [
        ("#1 b", "waits on a"),
        ("#1 c", "gated (needs approval)"),
        ("#1 d", "failed review"),
    ]
    assert (g["gates"], g["questions"], g["review"], g["releases"], g["stop"]) == (
        1,
        1,
        1,
        ["merge"],
        True,
    )
    assert g["usage"] == {"five": {"pct": 25.7, "cap": 80}, "week": {"pct": 0, "cap": 85}}


def test_picked_with_live_tick(tmp_path, monkeypatch):
    fixture(tmp_path, MAIN)
    (tmp_path / ".autopilot/picked.json").write_text('[{"id":"#1 a","name":"Runnable","since":5}]')
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "pgrep").write_text("#!/bin/sh\necho 123\n")
    (stub / "pgrep").chmod(0o755)
    want = bash(tmp_path, "2026-12-01", {"PATH": f"{stub}:{os.environ['PATH']}"})
    monkeypatch.setattr(state, "_tick_pid", lambda: 123)
    got = build_state(tmp_path, "2026-12-01", int(time.time()))
    assert got["picked"] == want["picked"] != []
    assert got["queue"] == want["queue"] == []
    assert got["tick"]["pid"] == 123


def test_pct_stale_and_live():
    u = {
        "five_hour": {"utilization": 0.257, "resetsAt": 2000},
        "seven_day": {"utilization": 0.5, "resetsAt": 1},
    }
    assert pct(u, "five_hour", 1000) == 25.7
    assert pct(u, "seven_day", 1000) == 0  # stale
    assert pct(u, "missing", 1000) == 0
    assert pct(None, "five_hour", 1000) == 0
    assert reset_in(u, "five_hour", 1000) == 1005
    assert reset_in(u, "missing", 1000) == 5
    assert reset_in(None, "five_hour", 1000) == 3600
