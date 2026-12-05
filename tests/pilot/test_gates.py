# ruff: noqa: E501
"""Parity cases of the bash tests for perms.sh, permgate.sh, ready.sh, due.sh (+ the starved.sh case of sched.test.sh)."""

import json
import subprocess
import time
from pathlib import Path

import pytest

from vipr.pilot.gates import drain, due, permgate, perms, perms_text, ready, starved


def git(root, *a):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, check=True, capture_output=True)


@pytest.fixture
def root(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".autopilot").mkdir()
    (tmp_path / ".claude").mkdir()
    return tmp_path


# -- perms ---------------------------------------------------------------------------------------

PERMS_TODO = """1. [ ] **#191 Tests**
   a. [ ] run it
      Test: `npx vitest run packages/x`, edits `packages/a/b.ts`
   b. [ ] next
2. [~] **#192 Pages**
   c. [~] sync pages
      Blocked: executor's Bash calls (`node scripts/pull-page.mjs`, `push-page.mjs`, `du`, `curl`) were denied
   d. [ ] other
      Test: `jq . x`
"""
PULL, PUSH = "Bash(node scripts/pull-page.mjs *)", "Bash(node scripts/push-page.mjs *)"


def test_perms_covered_and_blocked_line(root):
    (root / "todo.md").write_text(PERMS_TODO)
    assert perms(root, "#191 a") == []  # covered by npx; path ignored
    assert perms(root, "191a") == []
    want = [PULL, PUSH, "Bash(du *)"]
    assert perms(root, "#192 c") == want
    assert perms(root, "#192c") == want
    assert perms(root, "192d") == []


def test_perms_allowlists(root):
    (root / "todo.md").write_text(PERMS_TODO)
    (root / ".autopilot" / "allow.txt").write_text("Bash(du *)\n")
    assert perms(root, "192c") == [PULL, PUSH]
    (root / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": [PULL]}}))
    assert perms(root, "192c") == [PUSH]
    (root / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": [PULL, PUSH]}}))
    assert perms(root, "192c") == []


def test_perms_missing_inputs(root):
    assert perms(root, "192c") == []  # no todo.md
    (root / "todo.md").write_text(PERMS_TODO)
    assert perms(root, "192") == [] and perms(root, "c") == [] and perms(root, "999z") == []


def test_perms_text_every_rule_no_filter(root):
    t = "denied `node scripts/x.mjs`, `npm test`, `npm test`, `x.mjs`, `nosuchcmd_zz`, `a/b`"
    assert perms_text(root, t) == ["Bash(node scripts/x.mjs *)", "Bash(npm *)"]
    assert perms_text(root, "") == []


def test_allow_base_is_read(root):
    (root / "todo.md").write_text("1. [ ] **#5 T**\n   a. [ ] s\n      Test: `pytest -q`\n")
    assert perms(root, "5a") == []  # pytest is in allow.base


# -- permgate ------------------------------------------------------------------------------------

GATE_TODO = """1. [ ] **#301 Scripts**
   a. [ ] **Run x** (S)
      Test: `node scripts/x.mjs`, `npm test`
   b. [ ] **Plain** (S)
      Test: `npx vitest run packages/x`
2. [~] **#302 Pages**
   c. [~] **Sync pages** (S)
      Blocked: executor's Bash calls (`node scripts/pull-page.mjs`, `du`) were denied
"""


def test_permgate_packets(root):
    (root / "todo.md").write_text(GATE_TODO)
    now = int(time.time())
    assert permgate(root, "2026-01-01", now) == ["gated #301 a", "gated #302 c"]
    g = root / ".autopilot" / "gates"
    assert sorted(p.name for p in g.iterdir()) == ["301-a.md", "302-c.md"]
    a = (g / "301-a.md").read_text()
    assert a == (
        "---\nkind: permission\nstep: #301 a\n"
        "ask: Step #301 a Run x needs: Bash(node scripts/x.mjs *). Allow for autopilot?\n"
        "rules:\n  - Bash(node scripts/x.mjs *)\n"
        "evidence: Test: `node scripts/x.mjs`, `npm test`\nrecommend: allow\n---\n"
    )
    c = (g / "302-c.md").read_text()
    assert "  - Bash(node scripts/pull-page.mjs *)\n  - Bash(du *)\n" in c
    assert "retry: yes\n" in c and "evidence: Blocked:" in c
    assert not (g / "301-b.md").exists()  # covered step
    assert permgate(root, "2026-01-01", now) == []  # second run


def test_permgate_no_todo(root):
    assert permgate(root, "2026-01-01", 0) == []


# -- ready ---------------------------------------------------------------------------------------

READY_TODO = """# todo
1. [ ] **#1 — Done thing** (M)
   a. [x] **A** (S; sonnet). Files: `a.sh`.
      Test: `t/a.sh` passes.
   b. [x] **B** (S; sonnet).
      Test: second line.
2. [ ] **#2 — Open thing** (M)
   a. [x] **A** (S)
   b. [ ] **B** (S)
3. [ ] **#3 — Half** (M)
   a. [x] **A** (S)
   b. [~] **B** (S)
"""


@pytest.fixture
def rrepo(root):
    (root / "todo.md").write_text(READY_TODO)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root


def ahead(root):
    git(root, "switch", "-qc", "feat")
    (root / "f").write_text("x")
    git(root, "add", "f")
    git(root, "commit", "-qm", "f")


def test_ready_test_then_ship_once(rrepo):
    assert ready(rrepo) == ["ready to test #1 Done thing: `t/a.sh` passes. second line."]
    assert ready(rrepo) == []  # not ahead
    ahead(rrepo)
    assert ready(rrepo) == ["ready to ship #1 Done thing: ask commit / push / merge / deploy preview"]
    assert ready(rrepo) == []


def test_ready_outcomes_block_ship_latest_wins(rrepo):
    ahead(rrepo)
    (rrepo / ".autopilot" / "ready.seen").write_text("#1 test\n")
    o = rrepo / ".autopilot" / "outcomes.jsonl"
    o.write_text('{"id":"#1a","result":"review"}\n')
    assert ready(rrepo) == []
    o.write_text('{"id":"#1a","result":"review"}\n{"id":"#1a","result":"done"}\n')
    assert ready(rrepo)[0].startswith("ready to ship #1")


def test_ready_dirty_blocks_ship(rrepo):
    ahead(rrepo)
    (rrepo / ".autopilot" / "ready.seen").write_text("#1 test\n")
    (rrepo / "g").write_text("dirty")
    assert ready(rrepo) == []


def test_ready_no_test_line_review_blocks(rrepo):
    ahead(rrepo)
    (rrepo / ".autopilot" / "ready.seen").write_text("#1 test\n")
    (rrepo / "todo.md").write_text("1. [ ] **#1 — No tests** (M)\n   a. [x] **A** (S)\n")
    git(rrepo, "commit", "-qam", "notests")
    (rrepo / ".autopilot" / "outcomes.jsonl").write_text('{"id":"#1a","result":"review"}\n')
    assert ready(rrepo) == []


def test_ready_later_skipped(rrepo):
    (rrepo / ".autopilot" / "ready.later").write_text("#1\n")
    assert ready(rrepo) == []


def test_ready_form_b(rrepo):
    (rrepo / "todo.md").write_text(
        "# todo\n## #11577 — Form B thing\n- [x] **a. A** (S)\n  Test: `t/b.sh` passes.\n- [x] **b. B** (S)\n"
        "## #11578 — Other\n- [ ] **a. A** (S)\n  Test: nope\n"
    )
    assert ready(rrepo) == ["ready to test #11577 Form B thing: `t/b.sh` passes."]
    assert ready(rrepo) == []


def test_ready_queues_once_and_drain_runs_deliver_once(rrepo, tmp_path_factory, monkeypatch):
    skill = tmp_path_factory.mktemp("skill")
    (skill / "deliver.sh").write_text('#!/usr/bin/env bash\necho "$@" >> "$PWD/argv.log"\n')
    monkeypatch.setattr("vipr.pilot.gates.DELIVER_CMD", ["bash", str(skill / "deliver.sh")])
    q = rrepo / ".autopilot" / "deliver.queue"
    ready(rrepo)
    ready(rrepo)
    assert q.read_text() == "#1\n"
    for p in drain(rrepo, skill):
        p.wait()
    assert (rrepo / "argv.log").read_text() == "#1\n"
    assert q.read_text() == ""
    (rrepo / ".autopilot" / "ready.seen").unlink()
    ready(rrepo)  # re-announce: done id not re-queued
    for p in drain(rrepo, skill):
        p.wait()
    assert (rrepo / "argv.log").read_text() == "#1\n"


# -- starved -------------------------------------------------------------------------------------

def _sv(running=()):
    return {
        "slots": 4, "running": list(running), "usage": {"five": {"pct": 1, "cap": 80}, "week": {"pct": 1, "cap": 85}},
        "queue": [{"id": "#1 d", "name": "n", "meta": "S"}],
        "blocked": [
            {"id": "#1 g1", "name": "G1", "why": "gated (needs approval)"}, {"id": "#1 g2", "name": "G2", "why": "gated (needs approval)"},
            {"id": "#1 f", "name": "F", "why": "failed review"}, {"id": "#1 x", "name": "X", "why": "waits on g2"},
            {"id": "#1 y", "name": "Y", "why": "waits on g2"},
        ],
    }


def test_starved_unlocker_first_and_no_free_slot(root):
    assert starved(root, _sv()) == ["#1 g2|G2|approve|unlocks 2", "#1 g1|G1|approve|unlocks 0", "#1 f|F|retry|unlocks 0"]
    assert starved(root, _sv([{"id": f"t{i}", "desc": "x"} for i in range(4)])) == []
    assert starved(root, {}) == []


# -- due -----------------------------------------------------------------------------------------

CFG = {"sensors": {"index": "on-head-change", "code": "on-head-change", "page": "daily", "live": "daily", "analytics": "daily",
                   "deps": "weekly", "learn": "weekly"},
       "yield": {"min_outcomes": 5, "low": 0.2, "high": 0.6}, "url": None}


@pytest.fixture
def drepo(root, monkeypatch):
    git(root, "commit", "-q", "--allow-empty", "-m", "i")
    (root / ".autopilot" / "sensors").mkdir()
    for n in ["code", "ci", "self", "todo", "page", "live", "analytics", "deps"]:
        (root / ".autopilot" / "sensors" / f"{n}.sh").write_text("")
    monkeypatch.setenv("DUE_TODAY", "2026-11-30")
    return root


def run(root, state, cfg=CFG):
    (root / ".autopilot" / "config.json").write_text(json.dumps(cfg))
    (root / ".autopilot" / "state.json").write_text(json.dumps(state))
    return due(root, Path("/nonexistent"))


def head(root):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()


def test_due_head_and_daily_weekly(drepo):
    h = head(drepo)
    assert run(drepo, {"last": {"code": "old"}}) == ["code", "analytics", "deps"]
    assert run(drepo, {"last": {"code": h}}) == ["analytics", "deps"]
    base = {"code": h, "analytics": "2026-11-30", "deps": "2026-11-30"}
    assert run(drepo, {"last": {**base, "analytics": "2026-11-28", "deps": "2026-11-30"}}) == ["analytics"]
    assert run(drepo, {"last": {**base, "analytics": "2026-11-29"}}) == ["analytics"]
    assert run(drepo, {"last": base}) == []
    assert run(drepo, {"last": {**base, "deps": "2026-11-24"}}) == []  # weekly 6d
    assert run(drepo, {"last": {**base, "deps": "2026-11-23"}}) == ["deps"]  # weekly 7d


def test_due_yield_multiplier(drepo):
    h = head(drepo)
    base = {"code": h, "analytics": "2026-11-30", "deps": "2026-11-30"}
    low = {"analytics": {"n": 5, "ema": 0.1}}
    assert run(drepo, {"last": {**base, "analytics": "2026-11-28"}, "yield": low}) == []  # low yield 2d
    assert run(drepo, {"last": {**base, "analytics": "2026-11-26"}, "yield": low}) == ["analytics"]
    assert run(drepo, {"last": {**base, "analytics": "2026-11-28"}, "yield": {"analytics": {"n": 4, "ema": 0.1}}}) == ["analytics"]
    assert run(drepo, {"last": {**base, "deps": "2026-11-26"}, "yield": {"deps": {"n": 5, "ema": 0.9}}}) == ["deps"]
    assert run(drepo, {"last": base, "yield": {"analytics": {"n": 5, "ema": 0.9}}}) == []  # never below 1d


def test_due_url_gating(drepo):
    h = head(drepo)
    st = {"last": {"code": h, "analytics": "2026-11-30", "deps": "2026-11-30"}}
    assert run(drepo, st, {**CFG, "url": "http://x"}) == ["page", "live"]
    (drepo / ".autopilot" / "ui.url").write_text("http://127.0.0.1:9\n")
    assert run(drepo, st) == []  # dead ui.url


def test_due_defaults_and_missing_sensor_file(drepo):
    (drepo / ".autopilot" / "config.json").unlink(missing_ok=True)
    (drepo / ".autopilot" / "state.json").write_text("{}")
    assert due(drepo, Path("/nonexistent")) == ["code", "ci", "self", "todo", "analytics", "deps"]
    (drepo / ".autopilot" / "config.json").write_text('{"sensors":{"ghost":"daily"}}')
    assert due(drepo, Path("/nonexistent")) == []


def test_starved_missing_dep_is_unblock_with_why(root):
    sv = _sv()
    sv["blocked"] = [{"id": "#1 m", "name": "M", "why": "gated (needs: #9 missing)"}, {"id": "#1 w", "name": "W", "why": "waits on m"}]
    assert starved(root, sv) == ["#1 m|M: gated (needs: #9 missing)|unblock|unlocks 1"]
