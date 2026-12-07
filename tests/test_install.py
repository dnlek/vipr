import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ["sh", "git", "mkdir", "dirname", "cat", "env", "head"]


def _git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def env(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _git("init", "-q", "-b", "main", cwd=src)
    (src / "f").write_text("1")
    _git("add", ".", cwd=src)
    ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
    _git(*ident, "commit", "-qm", "i", cwd=src)
    _git("tag", "v0.1.0", cwd=src)
    (src / "f").write_text("2")
    _git(*ident, "commit", "-qam", "r2", cwd=src)
    _git("tag", "v0.2.0", cwd=src)
    (src / "f").write_text("3")
    _git(*ident, "commit", "-qam", "later", cwd=src)
    bare = tmp_path / "bare.git"
    _git("clone", "-q", "--bare", str(src), str(bare))

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for t in TOOLS:
        p = shutil.which(t)
        if p:
            (bin_ / t).symlink_to(p)
    log = tmp_path / "uv.log"
    uv = bin_ / "uv"
    uv.write_text(f'#!/bin/sh\necho "$@" >> {log}\n')
    uv.chmod(0o755)

    home = tmp_path / "home"
    home.mkdir()
    return {
        "HOME": str(home),
        "PATH": str(bin_),
        "VIPR_REPO": str(bare),
        "_log": log,
        "_home": home,
        "_bin": bin_,
    }


def run(env):
    e = {k: v for k, v in env.items() if not k.startswith("_")}
    return subprocess.run(
        ["sh", str(ROOT / "install.sh")], env=e, capture_output=True, text=True
    )


def test_clones_then_installs_editable(env):
    r = run(env)
    dest = env["_home"] / ".local/share/vipr"
    assert r.returncode == 0, r.stderr
    assert (dest / "f").exists()
    assert env["_log"].read_text().strip() == f"tool install --force --editable {dest}"
    assert "add ~/.local/bin to PATH" in r.stdout
    assert r.stdout.strip().endswith("next: vipr init")


def test_second_run_pulls(env):
    run(env)
    (env["_bin"] / "git").unlink()
    real = shutil.which("git")
    wrapper = env["_bin"] / "git"
    wrapper.write_text(
        f'#!/bin/sh\necho "$@" >> {env["_home"]}/git.log\nexec {real} "$@"\n'
    )
    wrapper.chmod(0o755)
    r = run(env)
    assert r.returncode == 0, r.stderr
    calls = (env["_home"] / "git.log").read_text()
    assert "--tags origin" in calls
    assert "pull --ff-only" not in calls
    assert "clone" not in calls


def _head_file(env):
    return (env["_home"] / ".local/share/vipr/f").read_text()


def test_defaults_to_latest_tag(env):
    r = run(env)
    assert r.returncode == 0, r.stderr
    assert _head_file(env) == "2"  # v0.2.0, not main's tip ("3")
    assert "vipr install: v0.2.0" in r.stdout


def test_ref_main_installs_tip(env):
    r = run({**env, "VIPR_REF": "main"})
    assert r.returncode == 0, r.stderr
    assert _head_file(env) == "3"


def test_update_moves_from_tag_to_main_and_back(env):
    run(env)
    assert _head_file(env) == "2"
    run({**env, "VIPR_REF": "main"})
    assert _head_file(env) == "3"
    run(env)
    assert _head_file(env) == "2"


def test_ref_tag_pins(env):
    r = run({**env, "VIPR_REF": "v0.1.0"})
    assert r.returncode == 0, r.stderr
    assert _head_file(env) == "1"


def test_no_git_exits_1(env):
    (env["_bin"] / "git").unlink()
    r = run(env)
    assert r.returncode == 1
    assert "git" in r.stderr


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="no shellcheck")
def test_shellcheck():
    r = subprocess.run(
        ["shellcheck", "-s", "sh", str(ROOT / "install.sh")], capture_output=True
    )
    assert r.returncode == 0, r.stdout
