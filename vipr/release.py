"""``vipr release <X.Y.Z> [--tag-only | --publish]``: dry run; bump, commit, tag, gh release."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from vipr.release_notes import notes


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


def cut(repo: Path, version: str, publish: bool, tag_only: bool = False) -> str:
    """Cut a release; return the notes. Raises ValueError on refusal."""
    m = re.fullmatch(r"v?(\d+\.\d+\.\d+)", version)
    if not m:
        raise ValueError(f"bad version: {version!r} (want X.Y.Z)")
    tag = f"v{m.group(1)}"
    if _git(repo, "status", "--porcelain").stdout.strip():
        raise ValueError("working tree is dirty")
    if _git(repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}").returncode == 0:
        raise ValueError(f"tag {tag} already exists")
    tags = _git(repo, "tag", "-l", "v*", "--sort=-v:refname").stdout.split()
    text = notes(repo, tags[0] if tags else None, tag)
    if not (publish or tag_only):
        return f"planned tag: {tag}\n{text}"
    pp = repo / "pyproject.toml"
    new = f'version = "{m.group(1)}"'
    pp.write_text(re.sub(r'^version = "[^"]*"', new, pp.read_text(), count=1, flags=re.M))
    ident = ["-c", "user.name=vipr-release", "-c", "user.email=release@localhost"]
    for args in (
        ["add", "pyproject.toml"],
        [*ident, "commit", "-m", f"release {tag}"],
        [*ident, "tag", "-a", tag, "-m", text],
    ):
        r = _git(repo, *args)
        if r.returncode:
            raise ValueError(r.stderr.strip() or f"git {args[-3:]} failed")
    return text


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="vipr release")
    ap.add_argument("version")
    ap.add_argument("--publish", action="store_true", help="commit, tag and gh release create")
    ap.add_argument("--tag-only", action="store_true", help="commit and tag locally; no gh release")
    ns = ap.parse_args(argv)
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", ns.version):
        print(f"bad version: {ns.version!r} (want X.Y.Z)", file=sys.stderr)
        return 2
    repo = Path.cwd()
    try:
        out = cut(repo, ns.version, ns.publish, ns.tag_only)
    except ValueError as e:
        print(f"vipr release: {e}", file=sys.stderr)
        return 1
    print(out)
    if ns.publish:
        tag = "v" + ns.version.lstrip("v")
        try:
            subprocess.run(
                ["gh", "release", "create", tag, "--notes-file", "-"],
                input=out, text=True, cwd=repo, check=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError) as e:
            print(f"vipr release: gh failed: {e}", file=sys.stderr)
            return 1
    return 0
