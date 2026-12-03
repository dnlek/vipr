import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ["sh", "git", "mkdir", "dirname", "cat", "env"]


def _git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def env(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _git("init", "-q", "-b", "main", cwd=src)
    (src / "f").write_text("1")
    _git("add", ".", cwd=src)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i", cwd=src)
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
    assert "pull --ff-only" in calls
    assert "clone" not in calls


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
