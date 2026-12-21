"""install.sh links agy-safe skills into AGENTS_HOME only when agy is on PATH."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "claude-workflow" / "install.sh"
AGY_SKILLS = {"todo", "next", "commit", "debt", "skip", "what-next", "tasks"}


def _run(tmp: Path, with_agy: bool) -> None:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    if with_agy:
        agy = bindir / "agy"
        agy.write_text("#!/bin/sh\n")
        agy.chmod(0o755)
    # minimal PATH: only the fake bin dir + system tools, never the real ~/.local/bin
    path = f"{bindir}:/usr/bin:/bin"
    env = {
        "PATH": path,
        "HOME": str(tmp / "home"),
        "CLAUDE_HOME": str(tmp / "claude"),
        "AGENTS_HOME": str(tmp / "agents"),
    }
    (tmp / "home").mkdir(exist_ok=True)
    subprocess.run(["bash", str(SCRIPT)], env=env, check=True, capture_output=True)


def test_agy_present_links_seven_skills(tmp_path):
    _run(tmp_path, with_agy=True)
    skills = tmp_path / "agents" / "skills"
    assert {p.name for p in skills.iterdir()} == AGY_SKILLS
    assert all(p.is_symlink() and (p / "SKILL.md").exists() for p in skills.iterdir())
    assert not (skills / "pilot").exists() and not (skills / "merge").exists()


def test_no_agy_no_agents_dir(tmp_path):
    assert not any((Path(d) / "agy").exists() for d in ["/usr/bin", "/bin"])
    _run(tmp_path, with_agy=False)
    assert not (tmp_path / "agents").exists()


def test_second_run_is_noop(tmp_path):
    _run(tmp_path, with_agy=True)
    skills = tmp_path / "agents" / "skills"
    before = {p.name: p.readlink() for p in skills.iterdir()}
    _run(tmp_path, with_agy=True)
    assert {p.name: p.readlink() for p in skills.iterdir()} == before
    assert not list(skills.glob("*.bak"))
