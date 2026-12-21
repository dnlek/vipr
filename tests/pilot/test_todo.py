from pathlib import Path

from vipr.pilot.todo import parse, step_kind

REPO = Path(__file__).resolve().parents[2]
T = "2026-12-01"


def step(line: str, extra: str = ""):
    items = parse(f"## #1 x\n{line}\n{extra}", T)
    return items[0].steps[0]


def test_both_step_forms_and_status():
    a = step("   a. [ ] **Name** (S; sonnet)")
    b = step("- [ ] **a. Name** (S; sonnet)")
    assert (a.id, a.name, a.status) == ("#1 a", "Name", " ")
    assert (b.id, b.name, b.status) == ("#1 a", "Name", " ")
    assert a.text == b.text == "**Name** (S; sonnet)"
    s = step("- [x] **b5. X**")
    assert (s.id, s.status, s.text) == ("#1 b5", "x", "**X**")


def test_step_kind():
    k = lambda line: step_kind(step(line))  # noqa: E731
    assert k("a. [ ] **N** (S; sonnet): x kind: fix y") == "fix"
    assert k("a. [ ] **N** (S; sonnet): do kind: docs-x.") == "docs-x"
    assert k("a. [ ] **N** (S; sonnet; needs b; approved 2026-12-10: why)") == "S-sonnet"
    assert k("a. [ ] **N** (M; haiku; docs; security)") == "M-haiku-docs-security"
    assert k("a. [ ] **N** (S; agy:gemini-pro; tests)") == "S-agy-tests"
    assert k("a. [ ] **N** (S; agy)") == "S-agy"
    assert k("a. [ ] **N** no meta") == "unknown"
    assert k("a. [ ] **N** (S): only size") == "unknown"
    assert k('a. [ ] **N** (S; sonnet) pass --kind K and "kind": 1') == "S-sonnet"
    assert k('a. [ ] **N** pass --kind K and "kind": 1') == "unknown"


def test_not_steps():
    items = parse("## #11577 Pack\n   - **(note) 1c. x**\n", T)
    assert items[0].id == 11577 and items[0].steps == []


def test_item_headers():
    assert parse("## #11577 Pack", T)[0].id == 11577
    assert parse("3. [ ] **#3 — T**", T)[0].id == 3
    assert parse("000003a. [ ] **#174 — X**", T)[0].id == 174
    assert parse("000000. [ ] **#192 — Y**", T)[0].id == 192
    assert parse("## #11577 foo #3", T)[0].id == 11577
    assert parse("- [ ] **a. Name** (S)", T) == []


def needs_of(meta: str, prior: str = "abcdm"):
    lines = [f"   {c}. [ ] **{c}**" for c in prior]
    items = parse("## #1 x\n" + "\n".join(lines) + f"\n   z. [ ] **Z** {meta}", T)
    return items[0].steps[-1]


def test_needs():
    assert needs_of("(M; needs b5, d)").needs == ["b5", "d"]
    assert needs_of("(M; needs a, b and c)").needs == ["a", "b", "c"]
    assert needs_of("(M; needs a\u2013c)").needs == ["a", "b", "c"]
    assert needs_of("(M; needs a-c; x)").needs == ["a", "b", "c"]
    assert needs_of("(M; needs a top-up)").needs == []
    assert needs_of("(M; sonnet)").needs == []


AP = (
    "- [ ] **a. Pay** (S; approved 2026-11-19: Daniel tops up OpenRouter, "
    "check limit_remaining ≥ $1.20 first, stop if lower)"
)


def test_precondition():
    assert 0 < len(step(AP).precond) <= 40
    assert step(AP + " precondition met 2026-11-30").precond == ""
    late = "- [ ] **a. X** (S; approved 2026-11-19: ok) Delete the dictionary top-up"
    assert step(late).precond == ""
    assert step("- [ ] **a. X** (S; needs a top-up)").precond != ""


def test_continuation_block_ends_at_unindented_line():
    items = parse("## #5 b\n- [ ] **a. A** (S).\n  more `x`\n\nplain\n- [ ] **b. B**\n", T)
    assert items[0].steps[0].text == "**A** (S).\n  more `x`\n"
    assert [s.id for s in items[0].steps] == ["#5 a", "#5 b"]


def test_files_line(tmp_path):
    todo = """## #5 — b
- [ ] **a. A** (S; sonnet). Files: `src/a.sh`.
- [ ] **b5. B** (S; sonnet).
  Files: `src/b.sh`, `docs/b/`. Reuse: `zzz`.
- [ ] **c. C** (S; sonnet). Files: `src/a.sh`.
"""
    s = parse(todo, T, root=tmp_path)[0].steps
    assert [x.files for x in s] == [["src/a.sh"], ["src/b.sh", "docs/b"], ["src/a.sh"]]


def test_files_inferred(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.ts").touch()
    (tmp_path / "src/b.ts").touch()
    todo = """## #7 — i
   a. [ ] **A** (S). Edit `src/a.ts` and run `npm test`.
   b. [ ] **B** (S). Look at `src/b.ts:12`.
   c. [ ] **C** (S). Only `npm test`.
   d. [ ] **D** (S). Also `./src/a.ts` and `src/a.ts` and `src/new.ts` and `/etc/passwd`.
"""
    s = parse(todo, T, root=tmp_path)[0].steps
    assert [x.files for x in s] == [["src/a.ts"], ["src/b.ts"], [], ["src/a.ts", "src/new.ts"]]


def test_repo_todo_md():
    items = {i.id: i for i in parse((REPO / "todo.md").read_text(), T, root=REPO)}
    steps = {s.id: s for s in items[28].steps}
    assert steps["#28 a"].status == "x"
    assert "#33 a" in {s.id for s in items[33].steps}
