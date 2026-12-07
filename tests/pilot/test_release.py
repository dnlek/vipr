# ruff: noqa: E501
"""`vipr pilot stack|ci-init|deliver|sched` (cases of the former bash stack, ci-init, deliver and sched tests)."""

import json
import subprocess

import pytest

from vipr.pilot.cli import main
from vipr.pilot.release import ci_init, deliver, stack

Y = ".github/workflows/test.yml"


def git(d, *a):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=d, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    return tmp_path


# -- stack ---------------------------------------------------------------------------------------


def test_stack(repo, capsys):
    (repo / "a.sh").write_text("echo\n")
    git(repo, "add", "-A")
    assert stack(repo) == ["shell"]
    (repo / "package.json").write_text("{}")
    (repo / "pyproject.toml").write_text("")
    assert stack(repo) == ["node", "uv", "shell"]
    assert main(["stack", str(repo)]) == 0
    assert capsys.readouterr().out == "node\nuv\nshell\n"


# -- ci-init -------------------------------------------------------------------------------------


def test_ci_init_node_and_overwrite_rules(repo):
    (repo / "package.json").write_text("{}")
    (repo / "tsconfig.json").write_text("{}")
    (repo / ".nvmrc").write_text("18\n")
    assert ci_init(repo) == (0, "")
    y = (repo / Y).read_text()
    for want in ("npm ci", "npm test --if-present", "npm run lint --if-present", "node-version-file: .nvmrc", "tsc --noEmit", "runs-on"):
        assert want in y
    assert "setup-uv" not in y
    assert ci_init(repo)[0] == 1  # refused
    (repo / Y).write_text(y + "MARK\n")
    assert ci_init(repo)[0] == 1
    assert "MARK" in (repo / Y).read_text()
    assert ci_init(repo, force=True) == (0, "")
    assert "MARK" not in (repo / Y).read_text()


def test_ci_init_uv_only(repo):
    (repo / "pyproject.toml").write_text("[project]\n")
    ci_init(repo)
    y = (repo / Y).read_text()
    assert "setup-uv@v5" in y and "uv sync" in y and "pytest" in y
    assert "setup-node" not in y


def test_ci_init_three_jobs_and_no_stack(repo):
    assert ci_init(repo)[0] == 1
    assert not (repo / Y).exists()
    (repo / "package.json").write_text("{}")
    (repo / "pyproject.toml").write_text("[project]\n")
    (repo / "test").mkdir()
    (repo / "test" / "a.test.sh").write_text("exit 0\n")
    git(repo, "add", "test")
    ci_init(repo)
    y = (repo / Y).read_text()
    assert y.count("runs-on") == 3
    for want in ("node-version: lts/*", "git ls-files", "actions/checkout@v4", "pull_request"):
        assert want in y


def test_ci_init_cli_exit_codes(repo, capsys):
    (repo / "package.json").write_text("{}")
    assert main(["ci-init", str(repo)]) == 0
    assert main(["ci-init", str(repo)]) == 1
    assert "exists; use --force" in capsys.readouterr().err
    assert main(["ci-init", "--force", str(repo)]) == 0


# -- deliver -------------------------------------------------------------------------------------


@pytest.fixture
def drepo(repo, tmp_path_factory, monkeypatch):
    skill = tmp_path_factory.mktemp("skill")
    (skill / "sensors").mkdir()
    (skill / "sensors" / "code.sh").write_text('#!/usr/bin/env bash\necho "[]"\n')
    bindir = tmp_path_factory.mktemp("bin")
    claude = bindir / "claude"
    claude.write_text('#!/usr/bin/env bash\nprintf "feat(x): did it (#9 a)\\n- one line\\n"\n')
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    (repo / "todo.md").write_text(
        "1. [x] **#9 — Thing** (S)\n"
        "   a. [x] **First** (S): do. Files: `one.txt`, `dir/two.txt` (new). Reuse: `zzz.txt`.\n"
        "   b. [x] **Second** (S): do. Files: `three.txt`. Not: x.\n"
    )
    (repo / "CHANGELOG.md").write_text("- #9 a: first\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    (repo / "dir").mkdir()
    (repo / "one.txt").write_text("1")
    (repo / "dir" / "two.txt").write_text("2")
    (repo / "three.txt").write_text("3")
    return repo, skill


def test_deliver_two_steps_two_groups_no_commit(drepo):
    repo, skill = drepo
    head = git(repo, "rev-parse", "HEAD")
    rc, out = deliver(repo, "9", skill)
    assert (rc, out) == (0, "deliver packet: .autopilot/gates/deliver-9.md")
    g = (repo / ".autopilot/gates/deliver-9.md").read_text()
    assert g.count("\nmessage:") == 2
    assert g.startswith("---\nkind: commit\nstep: #9\nask: Commit #9?\n")
    assert "approve-token: approved " in g and g.endswith("---\n")
    for f in ("- one.txt", "- dir/two.txt", "- three.txt"):
        assert f in g
    assert "zzz.txt" not in g
    assert "  feat(x): did it (#9 a)\n  - one line\n" in g
    assert git(repo, "rev-parse", "HEAD") == head


def test_deliver_attribution_and_id_with_hash(drepo):
    repo, skill = drepo
    assert deliver(repo, "#9", skill, attr="Co-Authored-By: X")[0] == 0
    assert "  Co-Authored-By: X\n" in (repo / ".autopilot/gates/deliver-9.md").read_text()


def test_deliver_blocked_on_findings(drepo):
    repo, skill = drepo
    (skill / "sensors" / "code.sh").write_text('#!/usr/bin/env bash\necho \'[{"fp":"a"},{"fp":"b"}]\'\n')
    assert deliver(repo, "9", skill) == (1, "deliver blocked: 2 findings")
    assert not (repo / ".autopilot/gates/deliver-9.md").exists()


def test_deliver_blocked_without_steps_or_changes(drepo):
    repo, skill = drepo
    assert deliver(repo, "77", skill) == (1, "deliver blocked: no finished steps for #77")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "all")
    assert deliver(repo, "9", skill) == (1, "deliver blocked: no changed files for #9")
    assert deliver(repo, "", skill)[0] == 2


def test_deliver_falls_back_when_claude_prints_nothing(drepo, tmp_path_factory, monkeypatch):
    repo, skill = drepo
    empty = tmp_path_factory.mktemp("e")
    (empty / "claude").write_text("#!/bin/sh\nexit 0\n")
    (empty / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{empty}:{__import__('os').environ['PATH']}")
    deliver(repo, "9", skill)
    assert "  chore: #9 a\n" in (repo / ".autopilot/gates/deliver-9.md").read_text()


# -- sched ---------------------------------------------------------------------------------------


def test_sched_cli_picks_from_piped_state_and_from_own_state(repo, capsys, monkeypatch):
    (repo / "todo.md").write_text("1. [ ] **#1 — x** (M)\n   a. [ ] **A** (S; sonnet). Files: `src/a.sh`.\n   b. [ ] **B** (S; sonnet). Files: `src/b.sh`.\n")
    (repo / ".autopilot").mkdir()
    assert main(["sched", str(repo)]) == 0  # no piped state: builds its own
    assert capsys.readouterr().out == "#1 a\n#1 b\n"
    state = {"slots": 1, "running": [], "queue": [{"id": "#1 b", "name": "n", "meta": "S"}], "usage": {"five": {"pct": 0, "cap": 80}, "week": {"pct": 0, "cap": 85}}}
    f = repo / "state.json"
    f.write_text(json.dumps(state))
    with f.open() as fh:
        monkeypatch.setattr("sys.stdin", fh)
        assert main(["sched", str(repo)]) == 0
    assert capsys.readouterr().out == "#1 b\n"


# -- commit-own ----------------------------------------------------------------------------------


def _own_repo(repo, monkeypatch):
    (repo / "todo.md").write_text(
        "1. [ ] **#9 x**\n   a. [~] **Mine** (S). Files: `a.txt`.\n   b. [~] **Other** (S). Files: `b.txt`, `c.txt`.\n"
    )
    (repo / "a.txt").write_text("a\n")
    (repo / "b.txt").write_text("b\n")
    git(repo, "add", "todo.md")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-qm", "init")
    (repo / "todo.md").write_text((repo / "todo.md").read_text() + "\n")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")


def test_commit_own_stages_only_claimed_files(repo, monkeypatch, capsys):
    _own_repo(repo, monkeypatch)
    assert main(["claim", "#9 a", str(repo)]) == 0
    assert main(["commit-own", "#9 a", "-m", "mine", str(repo)]) == 0
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt", "todo.md"]
    assert "b.txt" in git(repo, "status", "--porcelain")


def test_commit_own_refuses_other_claims_staged_path(repo, monkeypatch, capsys):
    _own_repo(repo, monkeypatch)
    main(["claim", "#9 a", str(repo)])
    main(["claim", "#9 b", str(repo)])
    git(repo, "add", "b.txt")
    before = git(repo, "rev-parse", "HEAD")
    assert main(["commit-own", "#9 a", "-m", "mine", str(repo)]) == 1
    assert git(repo, "rev-parse", "HEAD") == before
