# ruff: noqa: E501
"""Release helpers: `vipr pilot deliver <id>`, `ci-init [--force]`, `stack` (ports of the former bash deliver, ci-init and stack scripts)."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date
from pathlib import Path

CI_FILE = ".github/workflows/test.yml"
_SHELL_JOB = (
    "      - run: |\n          f=0\n"
    "          for t in $(git ls-files 'test/*.test.sh' '*/test/*.test.sh'); do bash \"$t\" || f=1; done\n"
    "          exit $f\n"
)


def stack(root: Path) -> list[str]:
    """Detected stacks (node|uv|shell), in that order."""
    out = []
    if (root / "package.json").is_file():
        out.append("node")
    if (root / "pyproject.toml").is_file():
        out.append("uv")
    r = subprocess.run(["git", "ls-files", "*.sh"], cwd=root, capture_output=True, text=True)
    if r.stdout.strip():
        out.append("shell")
    return out


def ci_init(root: Path, force: bool = False) -> tuple[int, str]:
    """Write .github/workflows/test.yml from the detected stacks. Returns (rc, stderr message)."""
    y = root / CI_FILE
    if y.exists() and not force:
        return 1, f"{CI_FILE} exists; use --force to overwrite"
    st = stack(root)
    if not st:
        return 1, "no stack detected (node/uv/shell); nothing written"
    out = "name: test\non: [push, pull_request]\njobs:\n"
    for s in st:
        out += f"  {s}:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n"
        if s == "node":
            v = "node-version-file: .nvmrc" if (root / ".nvmrc").is_file() else "node-version: lts/*"
            out += f"      - uses: actions/setup-node@v4\n        with:\n          {v}\n"
            out += "      - run: npm ci\n      - run: npm run lint --if-present\n      - run: npm test --if-present\n"
            if (root / "tsconfig.json").is_file():
                out += "      - run: npx tsc --noEmit\n"
        elif s == "uv":
            out += "      - uses: astral-sh/setup-uv@v5\n      - run: uv sync\n      - run: uv run pytest -q\n"
        else:
            out += _SHELL_JOB
    y.parent.mkdir(parents=True, exist_ok=True)
    y.write_text(out)
    return 0, ""


def _finished_steps(todo: str, sid: str) -> list[tuple[str, list[str]]]:
    """(letter, Files) of every `[x]` step of item #<sid>.
    shortcut: Files: parsed from backticked tokens, `:line` and `(new)` dropped; upgrade if steps list files differently."""
    on, out = False, []
    for line in todo.splitlines():
        if re.match(r"[0-9]+\. ", line):
            on = re.search(rf"\*\*#{re.escape(sid)}([^0-9]|$)", line) is not None
            continue
        if not (on and re.match(r" +[a-z]\. \[x\]", line)):
            continue
        files: list[str] = []
        i = line.find("Files:")
        if i >= 0:
            s = re.sub(r" (Reuse|Not):.*", "", line[i + 6 :], count=1)
            s = re.sub(r" `shortcut.*", "", s, count=1)
            for t in re.findall(r"`([^`]+)`", s):
                t = re.sub(r":[0-9]+(-[0-9]+)?$", "", t)
                if re.fullmatch(r"[A-Za-z0-9_./-]+", t):
                    files.append(t)
        out.append((line.lstrip()[0], files))
    return out


def _changed(root: Path) -> set[str]:
    r = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=root, capture_output=True, text=True)
    return {ln[3:].split(" -> ")[-1] for ln in r.stdout.splitlines()}


def _message(root: Path, sid: str, letter: str, files: list[str], cl: str, scopes: str, attr: str) -> str:
    rules = (
        f"Write a git commit message. Format: first line `<type>(<scope>): <summary> (#{sid} <letters>)`, then 1-3 lines "
        "starting with `- `. type: feat, fix, refactor, perf, test, chore, or docs. Scope: the area name used in recent "
        "commits. Output only the message, no code fence."
    )
    prompt = f"{rules}\nLetters: {letter}\nCHANGELOG entry: {cl}\nFiles: {' '.join(files)}\nRecent commits:\n{scopes}"
    try:
        msg = subprocess.run(["claude", "-p", prompt], cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.rstrip("\n")
    except OSError:
        msg = ""
    if not msg:
        msg = f"chore: #{sid} {letter}"
    return f"{msg}\n{attr}" if attr else msg


def deliver(root: Path, sid: str, skill_dir: Path, *, attr: str = "") -> tuple[int, str]:
    """Prepare the commit packet for todo item #<sid>; never commits or pushes. Returns (rc, stdout line).
    Writes .autopilot/gates/deliver-<sid>.md (kind: commit) or `deliver blocked: <n> findings`. attr = DELIVER_ATTR."""
    sid = sid.removeprefix("#")
    if not sid:
        return 2, "usage: vipr pilot deliver <id>"
    # gate: code sensor must print []
    r = subprocess.run(["bash", str(skill_dir / "sensors" / "code.sh")], cwd=root, capture_output=True, text=True)
    out = r.stdout.strip("\n")
    try:
        n = len(json.loads(out))
    except (ValueError, TypeError):
        n = 1
    if out != "[]" and n != 0:
        return 1, f"deliver blocked: {n} findings"

    tl = root / "todo.md"
    steps = _finished_steps(tl.read_text() if tl.is_file() else "", sid)
    if not steps:
        return 1, f"deliver blocked: no finished steps for #{sid}"

    changed = _changed(root)
    owner: dict[str, str] = {}  # a file shared by two steps goes in the later one
    for letter, files in steps:
        for f in files:
            if f in changed:
                owner[f] = letter

    log = subprocess.run(["git", "log", "--oneline", "-10"], cwd=root, capture_output=True, text=True).stdout.rstrip("\n")
    cl_path = root / "CHANGELOG.md"
    cl_lines = cl_path.read_text().splitlines() if cl_path.is_file() else []
    body = f"---\nkind: commit\nstep: #{sid}\nask: Commit #{sid}?\n"
    any_ = False
    for letter, _ in steps:
        fl = sorted(f for f, lt in owner.items() if lt == letter)
        if not fl:
            continue
        cl = "\n".join(x for x in cl_lines if re.match(rf"- #{re.escape(sid)} {letter}:", x))
        msg = _message(root, sid, letter, fl, cl, log, attr)
        body += "files:\n" + "".join(f"  - {f}\n" for f in fl) + "message: |\n" + "".join(f"  {m}\n" for m in msg.split("\n"))
        any_ = True
    if not any_:
        return 1, f"deliver blocked: no changed files for #{sid}"
    body += f"approve-token: approved {date.today().isoformat()}\n---\n"  # noqa: DTZ011
    g = root / ".autopilot" / "gates" / f"deliver-{sid}.md"
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text(body)
    return 0, f"deliver packet: .autopilot/gates/deliver-{sid}.md"
