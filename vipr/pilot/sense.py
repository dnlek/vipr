# ruff: noqa: E501
"""Sense and gitscan: port of the bash sense and gitscan scripts (claude-workflow/skills/autopilot).

Same files under .autopilot/, same output lines, same edge cases. Each helper takes the project root; none reads the process cwd.
Sensor plugins stay files (sensors/<name>.sh|md, repo override .autopilot/sensors/); a sensor's .sh still runs with bash.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .todo import _ITEM_HDR, _ITEM_NUM, _STEP_A, _STEP_B

_TICKS = re.compile(r"`([^`]+)`")


class SenseError(Exception):
    pass


def _broken(name: str, out: str) -> list[dict]:
    first = (out.split("\n")[0])[:120]
    return [
        {
            "fp": f"sensor-{name}-broken", "kind": "bug", "tag": "safe", "impact": 3, "effort": 2, "confidence": 0.9,
            "where": f"sensors/{name}.sh", "evidence": first, "fix": f"fix or remove sensor script {name}",
        }
    ]


def sense(root: Path, skill_dir: Path, name: str) -> str:
    """Run one sensor in the project root. Static -> .autopilot/sense/<name>.json (Seen removed), returns "static <n>".
    LLM (a .md exists) -> .autopilot/sense/<name>.out, returns "llm". Sets state.last.<name>. Raises SenseError for an unknown sensor."""
    a = root / ".autopilot"
    st = a / "state.json"
    (a / "sense").mkdir(parents=True, exist_ok=True)
    if not st.is_file():
        st.write_text("{}\n")
    md = sh = None
    for d in (a / "sensors", skill_dir / "sensors"):
        if md is None and (d / f"{name}.md").is_file():
            md = d / f"{name}.md"
        if sh is None and (d / f"{name}.sh").is_file():
            sh = d / f"{name}.sh"
    if sh is None and md is None:
        raise SenseError(f"no sensor {name}")
    out = ""
    if sh is not None:
        try:
            p = subprocess.run(
                ["bash", str(sh)], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                errors="replace", timeout=float(os.environ.get("SENSE_TIMEOUT") or 600),
            )
            out = p.stdout.rstrip("\n")
        except subprocess.TimeoutExpired:
            out = ""  # bash `timeout` kills the script; whatever it printed is lost in $(...) too
    if md is not None:
        (a / "sense" / f"{name}.json").unlink(missing_ok=True)
        (a / "sense" / f"{name}.out").write_text(out + "\n")
        res = "llm"
    else:
        try:
            findings = json.loads(out)
        except ValueError:
            findings = None
        if not isinstance(findings, list):
            findings = _broken(name, out)
        (a / "sense" / f"{name}.out").unlink(missing_ok=True)
        seen = (json.loads(st.read_text()) or {}).get("seen") or []
        # shortcut: a non-object finding (jq errors on .fp) is kept as-is, not a crash; upgrade if a sensor ever emits one
        kept = [f for f in findings if not (isinstance(f, dict) and f.get("fp") in seen)]
        (a / "sense" / f"{name}.json").write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n")
        res = f"static {len(kept)}"
    mark = datetime.date.today().isoformat()  # noqa: DTZ011
    try:
        cfg = json.loads((a / "config.json").read_text())
        on_head = (cfg.get("sensors") or {}).get(name) == "on-head-change"
    except (OSError, ValueError, AttributeError):
        on_head = False
    if on_head:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
        mark = r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else mark
    state = json.loads(st.read_text())
    if not isinstance(state, dict):
        raise SenseError("state.json is not an object")
    state.setdefault("last", {})
    if not isinstance(state["last"], dict):
        state["last"] = {}
    state["last"][name] = mark
    tmp = st.with_name("state.json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(st)
    return res


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, errors="replace")


def _env_int(k: str, default: int) -> int:
    try:
        return int(os.environ.get(k) or default)
    except ValueError:
        return default


def _item(line: str) -> str:
    m = _ITEM_NUM.match(line) or _ITEM_HDR.match(line)
    return m.group(1) if m else ""


def _step_status(line: str) -> str | None:
    m = _STEP_A.match(line)
    if m:
        return m.group(2)
    m = _STEP_B.match(line)
    return m.group(1) if m else None


def _ids(root: Path, dirty: set[str]) -> str:
    """Items (#N) that have a [x] step with a dirty file in its Files: line."""
    cur, inx, seen, out = "", False, set(), []
    for ln in (root / "todo.md").read_text(errors="replace").split("\n"):
        if _item(ln):
            cur, inx = _item(ln), False
            continue
        s = _step_status(ln)
        if s is not None:
            inx = s == "x"
        if ln[:1] not in (" ", "\t") and s is None:
            inx = False
        i = ln.find("Files:")
        if inx and i >= 0:
            for m in _TICKS.finditer(ln[i:]):
                if m.group(1) in dirty and cur not in seen:
                    seen.add(cur)
                    out.append(cur)
    return " ".join(out)


def gitscan(root: Path) -> str:
    """Uncommitted-work watchdog: one line when files > MAX_DIRTY (15), oldest dirty mtime > MAX_DIRTY_AGE_H (24)h or
    unpushed > MAX_UNPUSHED (10), else "". Never commits. Untracked non-ignored files (outside .autopilot/) are counted
    in the line, not a trigger by themselves."""
    if _git(root, "rev-parse", "--git-dir").returncode != 0:
        return ""
    now = int(time.time())
    n = unt = 0
    old = now
    paths: list[str] = []
    recs = _git(root, "status", "--porcelain=v1", "-z", "-uall").stdout.split("\0")
    skip = False
    for r in recs:
        if r == "":
            continue
        if skip:
            skip = False
            continue
        x, p = r[:2], r[3:]
        if x[:1] in ("R", "C"):
            skip = True
        if x == "??":
            if p.startswith(".autopilot/"):
                continue
            unt += 1
        n += 1
        paths.append(p)
        with contextlib.suppress(OSError):
            old = min(old, int((root / p).stat().st_mtime))
    age = (now - old) // 3600
    ahead = 0
    if _git(root, "rev-parse", "--abbrev-ref", "@{u}").returncode == 0:
        r = _git(root, "rev-list", "--count", "@{u}..HEAD")
        ahead = int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else 0
    if not (n > _env_int("MAX_DIRTY", 15) or (n > 0 and age > _env_int("MAX_DIRTY_AGE_H", 24)) or ahead > _env_int("MAX_UNPUSHED", 10)):
        return ""
    ids = _ids(root, set(paths)) if (root / "todo.md").is_file() and paths else ""
    s = f"dirty: {n} files (oldest {age}h{', ' + ids if ids else ''})"
    if unt:
        s += f", {unt} untracked"
    if ahead:
        s += f", {ahead} unpushed"
    return s + " → /deliver"
