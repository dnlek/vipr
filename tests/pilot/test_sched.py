# ruff: noqa: E501
"""pick() on the cases of the former bash sched test."""


import os

import pytest

from vipr.pilot.sched import pick
from vipr.pilot.todo import parse

MAIN = """# todo
## Plan
1. [ ] **#1 — x** (M)
   a. [ ] **A** (S; sonnet). Files: `src/a/x.sh`. Reuse: none.
   b. [ ] **B** (S; sonnet). Files: `src/b/y.sh`, `docs/b.md`.
   c. [ ] **C** (S; sonnet). Files: `src/a`. Reuse: x.
   d. [ ] **D** (S; sonnet): no file list here.
   e. [ ] **E** (S; sonnet). Files: `src/e.sh`.
2. [ ] **#11 — y** (M)
   j. [ ] **J** (S; sonnet). Files: `src/j.sh`.
"""
FORM_B = """## #5 — b
- [ ] **a. A** (S; sonnet). Files: `src/a.sh`.
- [ ] **b5. B** (S; sonnet).
  Files: `src/b.sh`.
- [ ] **c. C** (S; sonnet). Files: `src/a.sh`.
"""
INFER = """## #7 — i
   a. [ ] **A** (S). Edit `src/a.ts` and run `npm test`.
   b. [ ] **B** (S). Look at `src/b.ts:12`.
   c. [ ] **C** (S). Only `npm test`.
   d. [ ] **D** (S). Also `./src/a.ts`.
"""
FOUR = [{"id": f"t{i}", "desc": "x"} for i in range(1, 5)]

# (name, todo, queue, running, p5, p7, gate)
CASES = [
    ("disjoint", MAIN, ["#1 a", "#1 b"], [], 10, 10, None),
    ("overlap", MAIN, ["#1 a", "#1 c", "#1 b"], [], 10, 10, None),
    ("no Files alone", MAIN, ["#1 d", "#1 a"], [], 10, 10, None),
    ("no Files after picked", MAIN, ["#1 a", "#1 d"], [], 10, 10, None),
    ("five cap", MAIN, ["#1 a", "#1 b"], [], 80, 10, None),
    ("week cap", MAIN, ["#1 a"], [], 10, 90, None),
    ("4 running", MAIN, ["#1 a"], FOUR, 10, 10, None),
    (
        "slots-running",
        MAIN,
        ["#1 b", "#1 e"],
        [{"id": "t1", "desc": "code-writer: #1 a"}, {"id": "t2", "desc": "x"}, {"id": "t3", "desc": "x"}],
        10,
        10,
        None,
    ),
    ("overlap running", MAIN, ["#1 c", "#1 e"], [{"id": "t1", "desc": "code-writer: #1 a work"}], 10, 10, None),
    ("no Files vs running", MAIN, ["#1 d", "#1 e"], [{"id": "t1", "desc": "code-writer: #1 a work"}], 10, 10, None),
    ("gate", MAIN, ["#11 j", "#1 a"], [], 10, 10, "11-j.md"),
    ("no gate", MAIN, ["#11 j", "#1 a"], [], 10, 10, None),
    ("form B", FORM_B, ["#5 a", "#5 c", "#5 b5"], [], 10, 10, None),
    ("form B running", FORM_B, ["#5 b5", "#5 a"], [{"id": "t1", "desc": "x: #5 b5 go"}], 10, 10, None),
    ("inferred together", INFER, ["#7 a", "#7 b", "#7 c"], [], 10, 10, None),
    ("inferred alone", INFER, ["#7 c", "#7 a"], [], 10, 10, None),
    ("inferred clash", INFER, ["#7 a", "#7 d"], [], 10, 10, None),
    ("unmatched running", MAIN, ["#1 a"], [{"id": "t1", "desc": "x"}], 10, 10, None),
]

EXPECT = {
    "disjoint": ["#1 a", "#1 b"],
    "overlap": ["#1 a", "#1 b"],
    "no Files alone": ["#1 d"],
    "no Files after picked": ["#1 a"],
    "five cap": [],
    "week cap": [],
    "4 running": [],
    "slots-running": ["#1 b"],
    "overlap running": ["#1 e"],
    "no Files vs running": ["#1 e"],
    "gate": ["#1 a"],
    "no gate": ["#11 j", "#1 a"],
    "form B": ["#5 a", "#5 b5"],
    "form B running": ["#5 a"],
    "inferred together": ["#7 a", "#7 b"],
    "inferred alone": ["#7 c"],
    "inferred clash": ["#7 a"],
    "unmatched running": ["#1 a"],
}  # picks the bash picker gave on the same cases


@pytest.mark.parametrize("name,todo,queue,running,p5,p7,gate", CASES, ids=[c[0] for c in CASES])
def test_pick(tmp_path, name, todo, queue, running, p5, p7, gate):
    (tmp_path / "todo.md").write_text(todo)
    (tmp_path / "src").mkdir()
    for f in ("a.ts", "b.ts"):
        (tmp_path / "src" / f).touch()
    if gate:
        (tmp_path / ".autopilot/gates").mkdir(parents=True)
        (tmp_path / ".autopilot/gates" / gate).write_text("---\nkind: permission\n---\n")
    state = {
        "slots": 4,
        "running": running,
        "queue": [{"id": q, "name": "n", "meta": "S"} for q in queue],
        "usage": {"five": {"pct": p5, "cap": 80}, "week": {"pct": p7, "cap": 85}},
    }
    steps = {s.id: s for it in parse(todo, "2026-12-01", root=tmp_path) for s in it.steps}
    assert pick(state, steps, tmp_path) == EXPECT[name]


@pytest.mark.parametrize("claim_name", ["#1 b", "1-b"])
def test_pick_skips_claimed(tmp_path, claim_name):
    (tmp_path / "todo.md").write_text(MAIN)
    (tmp_path / ".autopilot/claims").mkdir(parents=True)
    (tmp_path / ".autopilot/claims" / f"{claim_name}.json").write_text(f'{{"session": "s", "pid": {os.getpid()}}}')
    state = {"slots": 4, "queue": [{"id": q} for q in ("#1 b", "#1 a")]}
    steps = {s.id: s for it in parse(MAIN, "2026-12-01", root=tmp_path) for s in it.steps}
    assert pick(state, steps, tmp_path) == ["#1 a"]
