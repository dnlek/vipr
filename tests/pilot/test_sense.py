# ruff: noqa: E501
"""Parity cases of the bash tests for the bash sense, gitscan, tidy and reorder scripts."""

import hashlib
import json
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from vipr.pilot.sense import SenseError, gitscan, sense
from vipr.pilot.upkeep import reorder, tidy

GOLDEN = Path(__file__).parent / "golden"
SKILL = Path(__file__).resolve().parents[2] / "claude-workflow" / "skills" / "autopilot"


def git(root, *a):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def age(path, hours):
    t = (datetime.now() - timedelta(hours=hours)).timestamp()  # noqa: DTZ005
    os.utime(path, (t, t))


# -- sense ---------------------------------------------------------------------------------------


@pytest.fixture
def srepo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    s = tmp_path / ".autopilot" / "sensors"
    s.mkdir(parents=True)
    (tmp_path / ".autopilot" / "state.json").write_text('{"seen":["fp-a"],"last":{}}')
    (tmp_path / ".autopilot" / "config.json").write_text('{"sensors":{"two":"on-head-change"}}')
    (s / "two.sh").write_text("""echo '[{"fp":"fp-a","kind":"bug"},{"fp":"fp-b","kind":"bug"}]'\n""")
    (s / "both.sh").write_text("echo raw-output\n")
    (s / "both.md").write_text("interpret\n")
    (s / "bad.sh").write_text("echo 'not json at all'; echo second\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_sense_static_filters_seen_and_marks_head(srepo):
    assert sense(srepo, SKILL, "two") == "static 1"
    found = json.loads((srepo / ".autopilot/sense/two.json").read_text())
    assert [f["fp"] for f in found] == ["fp-b"]
    st = json.loads((srepo / ".autopilot/state.json").read_text())
    assert st["last"]["two"] == git(srepo, "rev-parse", "HEAD") and st["seen"] == ["fp-a"]


def test_sense_script_plus_md_is_llm_and_keeps_raw_output(srepo):
    assert sense(srepo, SKILL, "both") == "llm"
    assert (srepo / ".autopilot/sense/both.out").read_text().rstrip("\n") == "raw-output"
    assert not (srepo / ".autopilot/sense/both.json").exists()
    assert json.loads((srepo / ".autopilot/state.json").read_text())["last"]["both"] == datetime.now().strftime("%Y-%m-%d")  # noqa: DTZ005


def test_sense_garbage_without_md_is_a_broken_finding(srepo):
    assert sense(srepo, SKILL, "bad") == "static 1"
    f = json.loads((srepo / ".autopilot/sense/bad.json").read_text())[0]
    assert f["fp"] == "sensor-bad-broken" and f["evidence"] == "not json at all" and f["where"] == "sensors/bad.sh"


def test_sense_unknown_sensor_and_missing_state(tmp_path):
    with pytest.raises(SenseError, match="no sensor nope"):
        sense(tmp_path, SKILL, "nope")
    (tmp_path / ".autopilot" / "sensors").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".autopilot" / "sensors" / "e.sh").write_text("echo '[]'\n")
    (tmp_path / ".autopilot" / "state.json").unlink(missing_ok=True)
    assert sense(tmp_path, SKILL, "e") == "static 0"
    assert "last" in json.loads((tmp_path / ".autopilot" / "state.json").read_text())


def test_sense_shipped_sensor_found_in_skill_dir(tmp_path):
    (tmp_path / "sensors").mkdir()
    (tmp_path / "sensors" / "z.sh").write_text("echo '[{\"fp\":\"q\"}]'\n")
    (tmp_path / "proj").mkdir()
    assert sense(tmp_path / "proj", tmp_path, "z") == "static 1"


# -- gitscan -------------------------------------------------------------------------------------


@pytest.fixture
def grepo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "base").write_text("a\n")
    git(tmp_path, "add", "base")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_gitscan_fresh_untracked_is_quiet_then_count_trigger(grepo):
    for i in range(1, 4):
        (grepo / f"f{i}").write_text("x\n")
    assert gitscan(grepo) == ""
    for i in range(4, 17):
        (grepo / f"f{i}").write_text("x\n")
    assert gitscan(grepo) == "dirty: 16 files (oldest 0h), 16 untracked → /deliver"


def test_gitscan_not_a_repo_is_quiet(tmp_path):
    assert gitscan(tmp_path) == ""


def test_gitscan_ignores_autopilot_dir_then_age_and_ids(grepo, monkeypatch):
    (grepo / ".autopilot").mkdir()
    (grepo / ".autopilot" / "s").write_text("x\n")
    (grepo / "f1").write_text("y\n")
    assert gitscan(grepo) == ""
    age(grepo / "f1", 30)
    (grepo / "todo.md").write_text(
        """## Plan
1. [ ] **#21 — A** (M)
   a. [x] **One** (S)
      Files: `other`, `f1`
   b. [ ] **Two** (S)
      Files: `f2`
2. [x] **#17 — B** (S)
   a. [x] **Z** (S) Files: `f1`
3. [ ] **#9 — C** (S)
   a. [ ] **Open** (S)
      Files: `f1`
"""
    )
    git(grepo, "add", "todo.md")
    git(grepo, "commit", "-qm", "t")
    (grepo / "todo.md").write_text((grepo / "todo.md").read_text() + "more\n")
    age(grepo / "todo.md", 30)
    want = "dirty: 2 files (oldest 30h, #21 #17), 1 untracked → /deliver"
    monkeypatch.setenv("MAX_DIRTY", "1")
    assert gitscan(grepo) == want
    monkeypatch.delenv("MAX_DIRTY")
    assert gitscan(grepo) == want  # age alone triggers


def test_gitscan_unpushed(grepo, tmp_path_factory, monkeypatch):
    remote = tmp_path_factory.mktemp("remote")
    git(remote, "init", "-q", "--bare")
    git(grepo, "remote", "add", "origin", str(remote))
    git(grepo, "push", "-q", "-u", "origin", "HEAD")
    assert gitscan(grepo) == ""
    for i in range(3):
        git(grepo, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    assert gitscan(grepo) == ""
    monkeypatch.setenv("MAX_UNPUSHED", "2")
    assert gitscan(grepo) == "dirty: 0 files (oldest 0h), 3 unpushed → /deliver"


# -- tidy ----------------------------------------------------------------------------------------

TIDY = """# Todo

## Plan

000003a. [ ] **#30 — Parent all done** (M)
   a. [x] **One** (S; done 2026-11-10)
   b. [~] **Two** skipped
   c. [-] **Three**

7. [x] **#31 — Old archived** (S; done 2026-11-01)
   a. [x] **Z** (S; done 2026-11-01)

9. [x] **#32 — Old not in changelog** (S; done 2026-11-01)

12. [ ] **#33 — Open** (S)
   a. [ ] **Open step**

## Questions
"""


def test_tidy_closes_archives_renumbers_then_is_idempotent(tmp_path):
    (tmp_path / "todo.md").write_text(TIDY)
    (tmp_path / "CHANGELOG.md").write_text("shipped #31 thing\n")
    assert tidy(tmp_path, "2026-11-20") == "5 changes"
    t = (tmp_path / "todo.md").read_text()
    assert "1. [x] **#30" in t.split("\n")[4]
    assert "#31" not in t and "#31" in (tmp_path / "todo.done.md").read_text()
    assert "**Z**" in (tmp_path / "todo.done.md").read_text() and "**Z**" not in t
    assert "2. [x] **#32" in t and "3. [ ] **#33" in t  # not in changelog stays; open untouched
    assert [ln.split(".")[0] for ln in t.split("\n") if ln[:1].isdigit()] == ["1", "2", "3"]
    assert len((tmp_path / ".autopilot" / "tidy.log").read_text().splitlines()) == 1
    done = (tmp_path / "todo.done.md").read_text()
    assert tidy(tmp_path, "2026-11-20") == "0 changes"
    assert (tmp_path / "todo.md").read_text() == t and (tmp_path / "todo.done.md").read_text() == done


def test_tidy_without_todo_and_env_today(tmp_path, monkeypatch):
    assert tidy(tmp_path) == "0 changes"
    (tmp_path / "todo.md").write_text(TIDY)
    (tmp_path / "CHANGELOG.md").write_text("shipped #31 thing\n")
    monkeypatch.setenv("TIDY_TODAY", "2026-11-20")
    assert tidy(tmp_path) == "5 changes"


# -- reorder -------------------------------------------------------------------------------------

BOARD = """# todo

## Plan

1. [ ] **#1 — Alpha** (S; 2026-11-18). First.
   a. [x] **One** (S; sonnet; done).
   b. [~] **Two** (S; sonnet; failed review). Left: x.
      Test: t2.
   c. [ ] **Three** (S; sonnet; needs a).
      Test: t3.

2. [ ] **#2 — Beta** (S; 2026-11-18). Second.
   a. [ ] **Four** (S; sonnet).

3. [ ] **#3 — Gamma** (S; 2026-11-18). Third.
   a. [ ] **Five** (S; sonnet).

## Review
- [ ] something
"""


@pytest.fixture
def board(tmp_path):
    (tmp_path / ".autopilot" / "commands").mkdir(parents=True)
    return tmp_path


def edits(root, *ops):
    (root / ".autopilot" / "commands" / "edits.jsonl").write_text("".join((o if isinstance(o, str) else json.dumps(o)) + "\n" for o in ops))


def test_reorder_each_op_and_reject_against_golden(board):
    (board / "todo.md").write_text(BOARD)
    base = hashlib.sha1(BOARD.encode()).hexdigest()[:12]
    edits(
        board,
        {"op": "move", "id": "#3", "before": "#1", "base": base},
        {"op": "move", "id": "#1c", "before": "#1b"},
        {"op": "skip", "id": "#2a"},
        {"op": "retry", "id": "#1b"},
        {"op": "note", "text": "add dark mode"},
        {"op": "bogus", "id": "#1"},
        {"op": "skip", "id": "#9a"},
        {"op": "move", "id": "#1a", "before": "#2a"},
        {"op": "note", "text": "x" * 501},
        {"op": "move", "id": "#2", "before": "#7", "base": "deadbeef0000"},
    )
    assert reorder(board, "2026-11-19") == "5 applied, 5 rejected"
    assert (board / "todo.md").read_text() == (GOLDEN / "reorder.todo.md").read_text()
    rows = [json.loads(ln) for ln in (board / ".autopilot" / "edits-result.jsonl").read_text().splitlines()]
    assert [f"{r['status']}|{r['why']}" for r in rows] == [
        "applied|", "applied|", "applied|", "applied|", "applied|",
        "rejected|unknown op", "rejected|id not found", "rejected|cross-item step move", "rejected|note too long",
        "rejected|stale base: before target gone",
    ]  # fmt: skip
    assert all(r["ts"] for r in rows)
    assert (board / ".autopilot" / "commands" / "edits.jsonl").read_text() == ""
    assert reorder(board) == "0 applied, 0 rejected"


def test_reorder_move_to_end_renumbers(board):
    (board / "todo.md").write_text(
        "# todo\n\n## Plan\n\n1. [ ] **#1 — A** (S).\n   a. [ ] **One** (S).\n   b. [ ] **Two** (S).\n\n2. [ ] **#8 — B** (S).\n\n3. [ ] **#9 — C** (S).\n\n## Review\n"
    )
    edits(board, {"op": "move", "id": "#8", "before": ""}, {"op": "move", "id": "#1a"})
    assert reorder(board) == "2 applied, 0 rejected"
    assert (board / "todo.md").read_text() == "# todo\n\n## Plan\n\n1. [ ] **#1 — A** (S).\n   b. [ ] **Two** (S).\n   a. [ ] **One** (S).\n\n2. [ ] **#9 — C** (S).\n\n3. [ ] **#8 — B** (S).\n\n## Review\n"


def test_reorder_note_keeps_backslashes_and_invalid_json_rejected(board):
    (board / "todo.md").write_text("# todo\n\n## Plan\n\n## Review\n")
    edits(board, {"op": "note", "text": "a\\nb\\\\c"}, "not json", {"op": "note", "text": ""})
    assert reorder(board, "2026-11-19") == "1 applied, 2 rejected"
    t = (board / "todo.md").read_text()
    assert "- a\\nb\\\\c (board, 2026-11-19)" in t and t.index("## Inbox") < t.index("a\\nb") < t.index("## Review")
    rows = [json.loads(ln) for ln in (board / ".autopilot" / "edits-result.jsonl").read_text().splitlines()]
    assert [r["why"] for r in rows] == ["", "invalid json", "empty note"] and rows[1]["raw"] == "not json"


def test_reorder_second_note_joins_existing_inbox(board):
    (board / "todo.md").write_text("# todo\n\n## Inbox\n\n- one\n\n## Review\n")
    edits(board, {"op": "note", "text": "two"})
    reorder(board, "2026-11-19")
    assert (board / "todo.md").read_text() == "# todo\n\n## Inbox\n\n- one\n- two (board, 2026-11-19)\n\n## Review\n"


def test_reorder_form_b_headers_bullets_and_multichar_letters(board):
    (board / "todo.md").write_text(
        """# todo

## #11577 Alpha
- [ ] **a. One** (S).
- [ ] **b5. Two** (S).
  Test: t2.
- [~] **c. Three** (S; failed review). Left: x.
  Test: t3.

## #11578 Beta
- [ ] **a. Four** (S).
"""
    )
    edits(
        board,
        {"op": "skip", "id": "#11577b5"},
        {"op": "move", "id": "#11577 c", "before": "#11577a"},
        {"op": "retry", "id": "#11577 c"},
        {"op": "skip", "id": "#11577b5"},
        {"op": "move", "id": "#11577a", "before": "#11578a"},
    )
    assert reorder(board) == "4 applied, 1 rejected"
    assert (board / "todo.md").read_text() == (
        "# todo\n\n## #11577 Alpha\n- [ ] **c. Three** (S). Left: x.\n  Test: t3.\n- [ ] **a. One** (S).\n- [-] **b5. Two** (S).\n  Test: t2.\n\n## #11578 Beta\n- [ ] **a. Four** (S).\n"
    )


def test_reorder_retry_rejects_done_step_and_leaves_todo(board):
    (board / "todo.md").write_text(BOARD)
    edits(board, {"op": "retry", "id": "#1a"})
    assert reorder(board) == "0 applied, 1 rejected"
    assert (board / "todo.md").read_text() == BOARD
    assert json.loads((board / ".autopilot" / "edits-result.jsonl").read_text())["why"] == "step not retryable ([x])"
    assert not list(board.glob(".todo.*"))
