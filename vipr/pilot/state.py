"""Pipeline state as one dict (port of the former bash state; same JSON shape, no LLM)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from .limits import pct
from .todo import _needs, parse

_TICK = re.compile(r"[c]laude.* -p /(pilot|autopilot|merge|deploy)")
_DATE = re.compile(
    r"(on or after|not before|dated|due( on)?|after) (20[0-9][0-9]-[0-9][0-9]-[0-9][0-9])"
)
_INLINE = re.compile(r"(^|[^A-Za-z])inline([^A-Za-z]|$)")
_HUMAN = re.compile(r"human step|human-tier|owner posts|owner runs|by hand")
_APPROVAL = re.compile(
    r"needs user|[Aa]pproves|spends|OpenRouter|never_auto"
    r"|(^|[^A-Za-z])([Pp]rod|R2|[Dd]eploy)([^A-Za-z]|$)"
)


def _is_tick(argv: list[str]) -> bool:
    """A claude process running a tick prompt; a shell quoting one in its command is not."""
    return Path(argv[0]).name == "claude" and bool(_TICK.search(" ".join(argv).strip()))


def _tick_etimes(pid: int) -> int | None:
    """Seconds the process has been running (ps -o etimes=), None if unknown."""
    cmd = ["ps", "-o", "etimes=", "-p", str(pid)]
    et = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    return int(et) if et.isdigit() else None


def _tick_pid() -> int | None:
    """Lowest pid whose command line matches a claude tick (pgrep -f ... | head -1)."""
    me = os.getpid()
    found = []
    for p in Path("/proc").glob("[0-9]*"):
        try:
            argv = (p / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        if int(p.name) != me and _is_tick(argv):
            found.append(int(p.name))
    return min(found) if found else None


def _cl(s: str) -> str:
    s = re.sub(r"\s*\(approved[^)]*\)", "", s)
    return re.sub(r"^\(S;[^)]*\)\s*", "", s)


def _json(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.stat().st_size else default
    except (OSError, ValueError):
        return default


def _cap(env: str, default: int):
    v = os.environ.get(env)
    if not v:
        return default
    try:
        f = float(v)
    except ValueError:
        return default
    return int(f) if f == int(f) else f


def _item_done(it) -> bool:
    if it.status == "x":
        return True
    return bool(it.steps) and all(
        t.status in ("x", "-") or (t.status == "~" and "skipped" in t.text) for t in it.steps
    )


def _why(s, step_text: str, meta: str, items, today: str) -> str:
    if s.status == "~":
        return "failed review"
    num, let = s.id[1:].split(" ", 1)
    by_id = {it.id: it for it in items}
    have = {t.id.split(" ", 1)[1]: t for t in by_id[int(num)].steps}
    for w in s.needs:
        if w.startswith("#"):
            n, _, sl = w[1:].partition(" ")
            it = by_id.get(int(n))
            tgt = next((t for t in it.steps if t.id == w), None) if it and sl else None
            if it is None or (sl and tgt is None):
                return f"gated (needs: {w} missing)"
            if (tgt.status != "x") if sl else not _item_done(it):
                return "waits on " + w
        elif w in have and have[w].status != "x" and w != let:
            return "waits on " + w
    m = _DATE.search(step_text)
    if m and m.group(3) > today:
        return "not before " + m.group(3)
    if _INLINE.search(meta):
        return "inline; retag haiku/sonnet or /next"
    if _HUMAN.search(step_text):
        return "gated (human)"
    if s.precond:
        return f"gated (precondition: {s.precond})"
    if _APPROVAL.search(step_text) and "approved 20" not in step_text:
        return "gated (needs approval)"
    free = _needs(step_text, set())[1]
    if free:
        return f"gated (needs: {free[:40]})"
    return ""


def _git_info(root: Path) -> dict:
    """Branch ("" detached/no repo) and local-change count outside .autopilot; never raises."""

    def run(*a: str) -> str:
        try:
            return subprocess.run(
                ["git", *a], cwd=root, capture_output=True, text=True, timeout=5
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "branch": run("branch", "--show-current").strip(),
        "dirty": len(run("status", "--porcelain", "--", ".", ":!.autopilot").splitlines()),
    }


def build_state(root: Path, today: str, now: int) -> dict:
    """today: date for "not before" gates (STATE_TODAY); now: epoch seconds."""
    a = root / ".autopilot"
    todo = root / "todo.md"
    done: list[dict] = []
    queue: list[dict] = []
    blocked: list[dict] = []
    q = rv = 0
    base = ""
    if todo.is_file():
        text = todo.read_text()
        items = parse(text, today, root=root)
        for item in items:
            if item.status == " " and not item.steps:
                why = "no lettered steps (add a. …)"
                blocked.append({"id": f"#{item.id}", "name": _cl(item.title), "why": why})
            for s in item.steps:
                if s.status == "-":
                    continue
                first = s.text.split("\n")[0]
                nm = re.sub(r"\*\*.*", "", re.sub(r"^\*\*", "", first))
                if s.status == "x":
                    done.append({"id": s.id, "name": nm})
                    continue
                mm = re.search(r"\([^)]*\)", first)
                meta = mm.group(0)[1:-1] if mm else ""
                md = re.sub(r";? *needs.*", "", meta, count=1) if mm else "?"
                why = _why(s, first, meta, items, today)
                if why:
                    blocked.append({"id": s.id, "name": _cl(nm), "why": why})
                else:
                    queue.append({"id": s.id, "name": _cl(nm), "meta": md})
        sec = ""
        for ln in text.split("\n"):
            if ln.startswith("## "):
                sec = (
                    "q"
                    if ln.startswith("## Questions")
                    else "r"
                    if ln.startswith("## Review")
                    else ""
                )
                continue
            if sec == "q" and re.search("[^ ]", ln):
                q += 1
            elif sec == "r" and re.match(r"[-0-9*]+[.)]? *\[ \]", ln):
                rv += 1
        base = hashlib.sha1(todo.read_bytes()).hexdigest()[:12]
    done = done[-20:]
    # shortcut: outcomes matched on the UTC date prefix of "ts" like the bash grep; non-JSON lines
    # are skipped (jq drops the whole list); upgrade if outcomes.jsonl gets a schema.
    day = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%d")
    pat = re.compile(r'"ts": *"' + day)
    try:
        lines = (a / "outcomes.jsonl").read_text().split("\n")
    except OSError:
        lines = []
    for ln in lines:
        if pat.search(ln):
            try:
                o = json.loads(ln)
            except ValueError:
                continue
            done.append({k: o.get(k) for k in ("id", "result", "score")})

    pid = _tick_pid()
    tick = None
    if pid is not None:
        try:
            last = (a / "live.log").read_text().rstrip("\n").split("\n")[-1][:120]
        except OSError:
            last = ""
        et = _tick_etimes(pid)
        tick = {"pid": pid, "last": last, "since": None if et is None else now - et}
    picked = _json(a / "picked.json", []) if pid is not None else []
    usage = _json(a / "usage.json", None)
    try:
        log = (a / "log.md").read_text().rstrip("\n").split("\n")[-5:]
    except OSError:
        log = []
    return {
        "slots": 4,
        "running": _json(a / "slots.json", []),
        "base": base,
        "done": done,
        "tick": tick,
        "picked": picked,
        "queue": [x for x in queue if x["id"] not in [p.get("id") for p in picked]],
        "blocked": blocked,
        "review": rv,
        "gates": len(list((a / "gates").glob("*.md"))),
        "questions": q,
        "releases": sorted(p.stem for p in (a / "commands").glob("*.md")),
        "stop": (a / "STOP").exists(),
        "usage": {
            "five": {"pct": pct(usage, "five_hour", now), "cap": _cap("FIVE_CAP", 80)},
            "week": {"pct": pct(usage, "seven_day", now), "cap": _cap("WEEK_CAP", 85)},
        },
        "log": [x for x in log if x],
        "git": _git_info(root),
    }
