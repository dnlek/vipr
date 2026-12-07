"""Release notes: CHANGELOG bullets added since a tag, grouped by date heading."""

import re
import subprocess
from pathlib import Path

_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return r.stdout


def notes(repo: Path, prev_tag: str | None, new_tag: str | None) -> str:
    base = prev_tag or _git(repo, "hash-object", "-t", "tree", "/dev/null").strip()
    diff = _git(repo, "diff", "-U0", f"{base}..HEAD", "--", "CHANGELOG.md")
    new_lines = _git(repo, "show", "HEAD:CHANGELOG.md").splitlines()
    groups: dict[str, list[str]] = {}
    lineno = 0
    for line in diff.splitlines():
        m = _HUNK.match(line)
        if m:
            lineno = int(m.group(1))
        elif line.startswith("+") and not line.startswith("+++"):
            if line.startswith("+- "):
                head = next(
                    (new_lines[i][3:].strip() for i in range(lineno - 1, -1, -1)
                     if new_lines[i].startswith("## ")),
                    "",
                )
                groups.setdefault(head, []).append(line[1:])
            lineno += 1
    parts = [f"### {h}\n" + "\n".join(b) + "\n" for h, b in groups.items()]
    body = "\n".join(parts)
    return f"## {new_tag}\n\n{body}" if new_tag else body
