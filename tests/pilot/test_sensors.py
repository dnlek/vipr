# ruff: noqa: E501
"""The static sensors (`sensors/{ci,code,deps,self}.sh` stay shell): cases of the former bash tests, run through subprocess."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SENSORS = Path(__file__).resolve().parents[2] / "claude-workflow" / "skills" / "pilot" / "sensors"
TOOLS = ["bash", "jq", "git", "grep", "tr", "sed", "cat", "rm", "mktemp", "head", "tail", "cut", "md5sum", "env", "dirname", "readlink", "awk", "sort", "wc"]


@pytest.fixture
def bindir(tmp_path):
    """A PATH dir holding a `vipr` shim (sensors call `vipr pilot stack`); stubs are written here too."""
    b = tmp_path / "bin"
    b.mkdir()
    shim = b / "vipr"
    shim.write_text(f'#!/bin/sh\nexec {sys.executable} -c "from vipr.cli import main; main()" "$@"\n')
    shim.chmod(0o755)
    return b


def stub(bindir, name, body):
    f = bindir / name
    f.write_text(f"#!/usr/bin/env bash\n{body}\n")
    f.chmod(0o755)


def repo(tmp_path, name="repo"):
    d = tmp_path / name
    d.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", "."], cwd=d, check=True)
    return d


def commit(d):
    subprocess.run(["git", "add", "-A"], cwd=d, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-q", "-m", "i"], cwd=d, check=True)


def sensor(name, d, bindir, env=None, path=None):
    e = {**os.environ, "PATH": path or f"{bindir}:{os.environ['PATH']}", **(env or {})}
    r = subprocess.run(["bash", str(SENSORS / name)], cwd=d, env=e, capture_output=True, text=True)
    return json.loads(r.stdout)


# -- code ----------------------------------------------------------------------------------------

needs_npm = pytest.mark.skipif(shutil.which("npm") is None, reason="npm not installed")


@needs_npm
def test_code_node_fail(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "package.json").write_text('{"name":"x","scripts":{"test":"echo error boom 3; exit 1"}}\n')
    commit(d)
    o = sensor("code.sh", d, bindir)
    assert len(o) == 1
    assert [o[0][k] for k in ("kind", "tag", "impact", "effort", "confidence")] == ["bug", "safe", 4, 2, 0.9]
    assert o[0]["fp"].startswith("code-npm-test-")


@needs_npm
def test_code_same_failure_same_fp_digits_stripped(tmp_path, bindir):
    fps = []
    for n, num in (("a", 3), ("b", 77)):
        d = repo(tmp_path, n)
        (d / "package.json").write_text(f'{{"scripts":{{"test":"echo error boom {num}; exit 1"}}}}\n')
        commit(d)
        fps.append(sensor("code.sh", d, bindir)[0]["fp"])
    assert fps[0] == fps[1]


def test_code_shell_test_fails_and_names_it(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "test").mkdir()
    (d / "test" / "x.test.sh").write_text("echo bad\nexit 1\n")
    commit(d)
    o = sensor("code.sh", d, bindir)
    assert len(o) == 1
    assert "test/x.test.sh" in o[0]["title"]


@needs_npm
def test_code_green(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "test").mkdir()
    (d / "test" / "x.test.sh").write_text("exit 0\n")
    (d / "package.json").write_text('{"scripts":{"test":"true"}}\n')
    commit(d)
    assert sensor("code.sh", d, bindir) == []


def test_code_bash_n_fail(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "bad.sh").write_text("if then\n")
    commit(d)
    assert len(sensor("code.sh", d, bindir)) == 1


# -- ci ------------------------------------------------------------------------------------------


@pytest.fixture
def ci_env(tmp_path, bindir):
    stub(bindir, "gh", 'case "$2" in\n  list) cat "$GH_RUNS" ;;\n  view) printf \'step\\nTypeError: boom at x.js:3\\nmore\\n\' ;;\nesac')
    runs = tmp_path / "runs"
    d = repo(tmp_path)
    (d / ".github" / "workflows").mkdir(parents=True)
    return d, bindir, {"GH_RUNS": str(runs)}, runs


def test_ci_no_test_workflow(ci_env):
    d, b, env, runs = ci_env
    (d / ".github/workflows/pr-review-status.yml").write_text("name: x\non: push\njobs: {}\n")
    runs.write_text("[]")
    o = sensor("ci.sh", d, b, env)
    assert [(o[0]["fp"], o[0]["impact"]), len(o)] == [("ci-no-test-workflow", 4), 1]
    assert "vipr pilot ci-init" in o[0]["fix"]


def test_ci_failed_run(ci_env):
    d, b, env, runs = ci_env
    (d / ".github/workflows/ci.yml").write_text("run: npm test\n")
    runs.write_text('[{"databaseId":7,"conclusion":"failure","name":"Build & Test","url":"https://gh/run/7","headSha":"abc"},{"databaseId":6,"conclusion":"success","name":"Lint","url":"u6","headSha":"a"}]')
    o = sensor("ci.sh", d, b, env)
    assert len(o) == 1
    assert (o[0]["fp"], o[0]["impact"], o[0]["where"]) == ("ci-build-test-fail", 5, "https://gh/run/7")
    assert "TypeError" in o[0]["evidence"]


def test_ci_green(ci_env):
    d, b, env, runs = ci_env
    (d / ".github/workflows/ci.yml").write_text("run: bash test.sh\n")
    runs.write_text('[{"databaseId":7,"conclusion":"success","name":"CI","url":"u","headSha":"a"}]')
    assert sensor("ci.sh", d, b, env) == []


def test_ci_no_workflows_dir(ci_env):
    d, b, env, runs = ci_env
    shutil.rmtree(d / ".github")
    runs.write_text("[]")
    assert sensor("ci.sh", d, b, env)[0]["fp"] == "ci-no-test-workflow"


def test_ci_gh_missing_skips_run_part(ci_env, tmp_path):
    d, _, _, _ = ci_env
    (d / ".github/workflows/ci.yml").write_text("run: pytest\n")
    nogh = tmp_path / "nogh"
    nogh.mkdir()
    for t in TOOLS:
        if p := shutil.which(t):
            (nogh / t).symlink_to(p)
    assert sensor("ci.sh", d, nogh, path=str(nogh)) == []


# -- deps ----------------------------------------------------------------------------------------

NPM = 'case "$1" in audit) echo "$AUDIT";; outdated) echo "$OUTDATED"; exit 1;; esac'


def test_deps_node_audit_and_outdated(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "package.json").write_text('{"name":"x"}\n')
    stub(bindir, "npm", NPM)
    env = {"AUDIT": '{"vulnerabilities":{"lodash":{"name":"lodash","severity":"high"},"minorpkg":{"name":"minorpkg","severity":"low"}}}', "OUTDATED": "{}"}
    o = sensor("deps.sh", d, bindir, env)
    assert len(o) == 1  # low ignored
    assert [o[0][k] for k in ("fp", "kind", "tag", "impact")] == ["deps-lodash-audit", "security", "safe", 4]
    env = {"AUDIT": '{"vulnerabilities":{}}', "OUTDATED": '{"left":{"current":"1.0.0","wanted":"1.0.1","latest":"1.2.0"},"big":{"current":"1.4.0","wanted":"1.4.0","latest":"2.0.0"}}'}
    o = {x["fp"]: x for x in sensor("deps.sh", d, bindir, env)}
    assert len(o) == 2
    assert [o["deps-left-outdated"][k] for k in ("kind", "tag", "impact")] == ["deps", "safe", 2]
    assert [o["deps-big-major"][k] for k in ("tag", "impact")] == ["never_auto", 2]


def test_deps_uv_audit_outdated_and_unusable_audit(tmp_path, bindir):
    d = repo(tmp_path)
    (d / "pyproject.toml").write_text('[project]\nname="x"\n')
    (d / "uv.lock").touch()
    stub(bindir, "uv", 'echo "$UVOUT"')
    stub(bindir, "uvx", 'echo "$PIPAUDIT"; exit 1')
    env = {
        "UVOUT": '[{"name":"req","version":"2.0.0","latest_version":"2.1.0"},{"name":"old","version":"1.0.0","latest_version":"3.0.0"}]',
        "PIPAUDIT": '{"dependencies":[{"name":"flask","version":"1.0","vulns":[{"id":"PYSEC-1"}]},{"name":"ok","version":"1","vulns":[]}]}',
    }
    o = {x["fp"]: x for x in sensor("deps.sh", d, bindir, env)}
    assert len(o) == 3
    assert (o["deps-flask-audit"]["impact"], o["deps-flask-audit"]["kind"]) == (4, "security")
    assert o["deps-old-major"]["tag"] == "never_auto"
    assert len(sensor("deps.sh", d, bindir, {**env, "PIPAUDIT": "not json"})) == 2


def test_deps_no_stack(tmp_path, bindir):
    assert sensor("deps.sh", repo(tmp_path), bindir) == []


# -- self ----------------------------------------------------------------------------------------


def test_self_sensor(tmp_path, bindir):
    d = tmp_path / "s"
    d.mkdir()
    assert sensor("self.sh", d, bindir) == []  # missing files -> clean
    a = d / ".autopilot"
    a.mkdir()
    lines = [f'{{"ts":"2026-11-1{i}","id":"#{i}","result":"blocked","reason":"pytest permission denied"}}' for i in (1, 2, 3)]
    lines.append('{"id":"#9","result":"blocked","reason":"unique thing"}')
    (a / "outcomes.jsonl").write_text("\n".join(lines) + "\n")
    (a / "runner.log").write_text("x\nTraceback (most recent call last):\n")
    first = sensor("self.sh", d, bindir)
    assert len(first) == 2 and all(x["fp"].startswith("self-") for x in first)
    assert first == sensor("self.sh", d, bindir)  # stable fps
    assert sum(x["confidence"] == 0.9 for x in first) == 1
    with (a / "log.md").open("w") as f:  # step picked 3x without shipping
        for i in (1, 2, 3):
            f.write(f"2026-11-2{i}T tick picked=#14 b sensor=none\n")
    assert len(sensor("self.sh", d, bindir)) == 3
