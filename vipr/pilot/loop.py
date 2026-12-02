# ruff: noqa: E501
"""One pass of the autopilot loop (port of one iteration of `loop()`, autopilot.sh:172-265)."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .limits import pct, reset_in
from .ports import Harness, Sink
from .sched import pick
from .state import build_state
from .todo import parse

_PW = "mcp__plugin_playwright_playwright__browser_"
PW = [_PW + n for n in (
    "navigate", "snapshot", "click", "evaluate", "emulate_media", "wait_for", "hover",
    "resize", "take_screenshot", "console_messages", "network_requests",
)]  # fmt: skip
SKILL_DIR = Path(__file__).resolve().parents[2] / "claude-workflow" / "skills" / "autopilot"


_LAST_GS: dict[str, str] = {}  # lastgs per project root: gitscan line already announced


def _env(name: str, default: str) -> str:
    return os.environ.get(name) or default


@dataclass
class Config:
    """Every option of autopilot.sh:4-33; defaults come from the same env vars."""

    root: Path = field(default_factory=lambda: Path())
    branch: str = field(default_factory=lambda: _env("BRANCH", "current"))  # current | daily
    on_idle: str = field(default_factory=lambda: _env("ON_IDLE", "ask"))  # quit | repl | ask | wait
    once: bool = field(default_factory=lambda: bool(os.environ.get("ONCE")))
    rc: str = field(default_factory=lambda: os.environ.get("RC", ""))  # "" off, "1" default name, else the name
    cont: bool = field(default_factory=lambda: bool(os.environ.get("CONT")))
    five_cap: float = field(default_factory=lambda: float(_env("FIVE_CAP", "80")))
    week_cap: float = field(default_factory=lambda: float(_env("WEEK_CAP", "85")))
    idle_sleep: int = field(default_factory=lambda: int(_env("IDLE_SLEEP", "3600")))
    limit_sleep: int = field(default_factory=lambda: int(_env("LIMIT_SLEEP", "1800")))
    model: str = field(default_factory=lambda: _env("MODEL", "haiku"))
    budget: float = field(default_factory=lambda: float(_env("TICK_BUDGET", "1.5")))
    sense_budget: float = field(default_factory=lambda: float(_env("SENSE_BUDGET", "0.5")))
    hub: bool = field(default_factory=lambda: bool(os.environ.get("HUB")))


def _sh(cfg: Config, script: str, *args: str, stdin: str | None = None) -> str:
    """Run a not-yet-ported helper from the skill dir in the project root; stdout, "" on any failure."""
    try:
        p = subprocess.run(
            ["bash", str(SKILL_DIR / script), *args],
            cwd=cfg.root, input=stdin, capture_output=True, text=True, timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout


def _git(cfg: Config, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cfg.root, capture_output=True, text=True)


def _today() -> str:
    return os.environ.get("STATE_TODAY") or datetime.date.today().isoformat()  # noqa: DTZ011


def _usage(a: Path) -> dict | None:
    try:
        return json.loads((a / "usage.json").read_text())
    except (OSError, ValueError):
        return None


def clear_slots(root: Path) -> None:
    a = root / ".autopilot"
    if a.is_dir():
        (a / "slots.json").write_text("[]\n")
    (a / "picked.json").unlink(missing_ok=True)


def _stop_real(cfg: Config) -> bool:
    """Port of stop_real (:125): STOP file, or branch neither autopilot/* nor the recorded one."""
    a = cfg.root / ".autopilot"
    if (a / "STOP").exists():
        return True
    cb = _git(cfg, "branch", "--show-current").stdout.strip()
    if cb.startswith(os.environ.get("PREFIX") or "autopilot/"):
        return False
    try:
        return cb != (a / "branch").read_text().strip()
    except OSError:
        return cb != ""


@dataclass
class LoopMemory:
    """The bash loop globals (lastwhy, lastg, laststop, lastpk, pkn, laststarved) that dedup events across passes."""

    lastwhy: str = ""
    lastg: str = ""
    laststop: bool = False
    lastpk: str = ""
    pkn: int = 0
    laststarved: str = ""


_REAL_CMDS = {"uv", "npm", "npx", "git", "gh", "pytest", "python3", "bash", "curl", "wrangler", "claude"}
_WIDE = re.compile(r"denied|permission (denied|required)|approval required", re.I)


def _count_gates(a: Path) -> int:
    return len(list((a / "gates").glob("*.md")))


def reask(mem: LoopMemory, root: Path, n: int) -> None:
    """Port of reask (:119): n>=1 gates and nothing runnable -> forget laststarved/lastg, at most every REASK_SEC."""
    r = int(_env("REASK_SEC", "1800"))
    if n < 1:
        return
    a = root / ".autopilot"
    now = time.time()
    for f in (a / "asking", a / "reask.ts"):
        if f.exists() and int(now) - int(f.stat().st_mtime) < r:
            return
    mem.laststarved = mem.lastg = ""
    a.mkdir(exist_ok=True)
    (a / "reask.ts").touch()


def _allowed(root: Path, c: str) -> bool:
    """True when a project allow rule (.autopilot/allow.txt, .claude/settings{,.local}.json) covers `Bash(c *)`; perms.sh `covered` port."""
    pats: list[str] = []
    with contextlib.suppress(OSError):
        pats += (root / ".autopilot" / "allow.txt").read_text().split("\n")
    for f in ("settings.json", "settings.local.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            pats += json.loads((root / ".claude" / f).read_text())["permissions"]["allow"]
    # shortcut: allow.base not read (it covers pytest/grep, which the advice text still names); upgrade with perms.sh port in step k
    for p in pats:
        if not (isinstance(p, str) and p.startswith("Bash(") and p.endswith(")")):
            continue
        b = p[5:-1].replace(":*", " *")
        if (b.endswith("*") and f"{c} ".startswith(b[:-1])) or b == c:
            return True
    return False


def why_idle(mem: LoopMemory, root: Path, sink: Sink, raw: Path, out: str, pk: str) -> None:
    """Port of why_idle (:76): one-line reason a tick ran nothing -> .autopilot/why-idle, one event per distinct text, gate packets."""
    a = root / ".autopilot"
    kind, stuck = "permission", False
    if pk and pk != "none":  # same step picked on consecutive non-WORKED ticks = stuck at 2
        if pk == mem.lastpk:
            mem.pkn += 1
        else:
            mem.lastpk, mem.pkn = pk, 1
        stuck = mem.pkn >= 2
    else:
        mem.lastpk, mem.pkn = "", 0
    sid = pk.split(",")[0]
    g = a / "gates" / (sid.removeprefix("#").replace(" ", "-") + ".md")
    try:
        rawt = raw.read_text(errors="replace")
    except OSError:
        rawt = ""
    m = re.search(r"denied: *([A-Za-z0-9_./-]+)", rawt, re.I)
    c, nodeny = (m.group(1) if m else ""), False
    if c and c not in _REAL_CMDS and not shutil.which(c):  # "denied: starved" is prose, not a denial
        c, nodeny = "", True
    if not c and not nodeny:  # wider net: backticked command-like tokens on denied / permission / approval lines
        d = [ln for ln in (rawt + "\n" + out + "\n").split("\n") if _WIDE.search(ln)]
        if d:
            first = (_sh(Config(root=root), "perms.sh", "--text", stdin="\n".join(d) + "\n").splitlines() or [""])[0]  # shortcut: calls perms.sh, port in step k
            c = re.sub(r" \*\)$", "", re.sub(r"^Bash\(", "", first))
            if not c:
                c, kind = f"step {sid.removeprefix('#')}", "needs user"
    bl = next((ln for ln in out.split("\n") if "Blocked:" in ln), "")
    b = re.sub(r".*Blocked: *", "", bl, count=1) if bl else ""
    if c or (stuck and not b):
        if c:
            t = f"permission denied: {c} → add Bash({c} *) to .claude/settings.json" if kind == "permission" else f"permission denied: {c}"
            if kind == "permission" and _allowed(root, c):
                t = f"permission denied: {c} (step {sid.removeprefix('#')}, not covered by allow rules)"
        else:
            kind, c, t = "needs user", f"step {sid.removeprefix('#')}", "made no progress"
        if stuck:
            t = f"{sid} stuck: {t}"
        tl = root / "todo.md"
        done = re.compile(r"\[x\].*" + " ?".join(re.escape(p) for p in sid.split(" ")) + r"([^A-Za-z0-9]|$)")
        stale = kind == "permission" and g.is_file() and "kind: permission" in g.read_text() and f"`{c}`" not in g.read_text()  # a new denial replaces an old permission packet
        if pk and pk != "none" and (not g.exists() or stale) and not (tl.is_file() and any(done.search(ln) for ln in tl.read_text(errors="replace").split("\n"))):
            (a / "gates").mkdir(parents=True, exist_ok=True)
            ask, ev_ = f"Step {sid} was denied `{c}`: allow it, rewrite the step, or skip?", f"denied `{c}` while running step {sid}"
            if kind == "needs user" and b and not stuck:  # no command in the denial text: ask about the Blocked line
                ask, ev_ = f"Step {sid} was blocked: {b[:120]}: rewrite or skip?", f"blocked while running step {sid}"
            g.write_text(f"---\nkind: {kind}\nstep: {sid}\nask: {ask}\nevidence: {ev_}\nrecommend: allow\napprove-token: approved {datetime.date.today().isoformat()}\n---\n")  # noqa: DTZ011
    elif b:
        t = f"blocked: {b}"
    elif pk == "none":
        gl = a / "gates.later"
        t = f"nothing runnable: {_count_gates(a)} gated, {gl.read_text().count(chr(10)) if gl.exists() else 0} waiting"
        reask(mem, root, _count_gates(a))
    else:
        return
    a.mkdir(exist_ok=True)
    (a / "why-idle").write_text(f"{time.strftime('%H:%M')} {t}\n")
    if t != mem.lastwhy:
        sink.event(f"idle: {t}")
    mem.lastwhy = t


def _starved(cfg: Config, mem: LoopMemory, sink: Sink, state: dict) -> None:
    """Post-tick starved-steps event (:256-265): one event per distinct set, gates.later filtered, deduped."""
    a = cfg.root / ".autopilot"
    a.mkdir(exist_ok=True)
    gl = a / "gates.later"
    gl.touch()
    cutoff = (datetime.date.today() - datetime.timedelta(seconds=int(_env("LATER_SEC", "86400")))).isoformat()  # noqa: DTZ011
    later: set[str] = set()
    for k in gl.read_text().split("\n"):
        m = re.search(r" (\d{4}-\d{2}-\d{2})$", k)
        if m:
            k = k[: m.start()]
            if m.group(1) <= cutoff:
                continue
        later.add(k)
    raw = _sh(cfg, "starved.sh", stdin=json.dumps(state))  # shortcut: calls starved.sh, port in step k
    rows = [ln.split("|") for ln in raw.split("\n") if ln.split("|")[0] not in later]
    rows = [r + [""] * (3 - len(r)) for r in rows if "".join(r).strip()]
    st = "; ".join(f"{r[0]} {r[1]} [{r[2]}]" for r in rows)
    ids = sorted({r[0] for r in rows if r[0].strip()})
    seen_f = a / "starved.seen"
    new = len([i for i in ids if i not in seen_f.read_text().split("\n")]) if seen_f.exists() else 0
    if st and (new > 0 or not mem.laststarved):
        sink.event(f"starved ({len(st.split('; '))}): {st}")
    seen_f.write_text("".join(i + "\n" for i in ids))
    mem.laststarved = st


def pass_once(cfg: Config, harness: Harness, sink: Sink, mem: LoopMemory | None = None) -> str:
    """One iteration, no sleeps, no on-idle branch. "STOP" | "IDLE" (paused, nothing run) | "WORKED"."""
    mem = mem or LoopMemory()
    root = cfg.root
    a = root / ".autopilot"
    if (a / "STOP").exists():
        return "STOP"
    now = int(time.time())
    usage = _usage(a)
    u5, u7 = pct(usage, "five_hour", now), pct(usage, "seven_day", now)
    for key, cap, u in (("five_hour", cfg.five_cap, u5), ("seven_day", cfg.week_cap, u7)):
        if u >= cap:
            if (a / "FORCE").exists():
                sink.event(f"force: running one tick past {key} cap")
                continue
            sink.event(f"paused: {key} usage {u:g}% ≥ cap {cap:g}%, resumes in {reset_in(usage, key, now) // 60} min")
            return "IDLE"
    if cfg.branch == "current":
        cur = _git(cfg, "branch", "--show-current").stdout.strip()
        if not cur:
            sink.event("refusing: detached HEAD")
            return "STOP"
        a.mkdir(exist_ok=True)
        (a / "branch").write_text(cur + "\n")
    else:
        (a / "branch").unlink(missing_ok=True)
        br = f"autopilot/{_today()}"  # made here: headless claude can't approve git checkout
        if (
            _git(cfg, "branch", "--show-current").stdout.strip() != br
            and _git(cfg, "switch", br).returncode != 0
            and _git(cfg, "switch", "-c", br).returncode != 0
        ):
            sink.event(f"refusing: cannot switch to {br}")
            return "STOP"
    for k in ("merge", "deploy-preview", "deploy-prod"):  # user-approved release commands queued by /merge etc.
        qf = a / "commands" / f"{k}.md"
        if not qf.exists():
            continue
        harness.run(f"/{k} exec", budget=cfg.budget, on_event=sink.event, extra_tools=["Bash(gh *)"])
        sink.event(f"release: {k} finished (see log.md)")
        qf.unlink(missing_ok=True)
    if cfg.hub:
        for ln in _sh(cfg, "ready.sh").splitlines():  # shortcut: calls ready.sh, port in step k
            sink.event(ln)
    ed = a / "commands" / "edits.jsonl"
    if ed.is_file() and ed.stat().st_size:
        sink.event(f"board: {_sh(cfg, 'reorder.sh').strip()}")  # shortcut: calls reorder.sh, port in step k
    # tidy todo.md before the tick; gitscan once per pass, deduped (an empty line resets)
    tl = (_sh(cfg, "tidy.sh").split() or ["0"])[0]  # shortcut: calls tidy.sh, port in step k
    if tl.isdigit() and int(tl) > 0:
        sink.event(f"tidy: {tl} changes")
    gs = (_sh(cfg, "gitscan.sh").splitlines() or [""])[0]  # shortcut: calls gitscan.sh, port in step k
    if gs and gs != _LAST_GS.get(str(root), ""):
        sink.event(gs)
    _LAST_GS[str(root)] = gs
    _sh(cfg, "ready.sh", "drain")  # shortcut: calls ready.sh, port in step k
    # sense lane: one due sensor per pass, with a free slot and 5h usage under the cap
    today = _today()
    state = build_state(root, today, now)
    sn = (_sh(cfg, "due.sh").splitlines() or [""])[0]  # shortcut: calls due.sh, port in step k
    if sn and u5 < cfg.five_cap and len(state["running"]) < state["slots"]:
        r = (_sh(cfg, "sense.sh", sn).strip().splitlines() or [""])[-1]  # shortcut: calls sense.sh, port in step k
        if r == "static 0":
            sink.event(f"sense: {sn} clean")
        elif r.startswith("static ") or r == "llm":
            harness.run(f"/autopilot sense {sn}", budget=cfg.sense_budget, on_event=sink.event, extra_tools=PW)
            sink.event(f"sense: {sn} → {r.removeprefix('static ')} findings")
    for ln in _sh(cfg, "permgate.sh").splitlines():  # shortcut: calls permgate.sh, port in step k
        sink.event(f"permission needed: {ln.split(None, 1)[-1]}")
    state = build_state(root, today, now)
    steps = {s.id: s for it in parse((root / "todo.md").read_text() if (root / "todo.md").is_file() else "", today, root=root) for s in it.steps}
    pk = pick(state, steps, root)
    a.mkdir(exist_ok=True)
    (a / "picked.json").write_text(
        json.dumps([{"id": q["id"], "name": q["name"], "since": now} for q in state["queue"] if q["id"] in pk], separators=(",", ":")) + "\n"
    )
    res = harness.run(f"/autopilot picked: {','.join(pk) or 'none'}", budget=cfg.budget, on_event=sink.event)
    (a / "FORCE").unlink(missing_ok=True)
    clear_slots(root)
    usage = _usage(a)
    u5, u7 = pct(usage, "five_hour", now), pct(usage, "seven_day", now)
    last = (res.out.rstrip("\n").split("\n") or [""])[-1]
    with (a / "runner.log").open("a") as f:
        f.write(f"{datetime.datetime.now().astimezone().isoformat(timespec='seconds')} {last}\n")
    if any(k in last for k in ("STOP", "fail", "blocked", "review")):
        sink.event(f"tick: {last.removeprefix('AUTOPILOT: ')} (5h {u5:g}% wk {u7:g}%)")
    if cfg.hub:
        for ln in _sh(cfg, "ready.sh").splitlines():  # shortcut: calls ready.sh, port in step k
            sink.event(ln)
    if cfg.hub:
        _starved(cfg, mem, sink, build_state(root, today, now))
    pks = ",".join(pk) or "none"
    if re.search(r"usage limit|rate limit|limit reached|overloaded", res.out, re.I):  # bash sleeps here; caller's job
        return "IDLE"
    if "AUTOPILOT: STOP" in res.out:  # a STOP with no real stop is a blocked step (:268): IDLE
        if _stop_real(cfg):
            sink.event("STOP: autopilot stopped")
            return "STOP"
        w0 = mem.lastwhy
        why_idle(mem, root, sink, res.raw, res.out, pks)
        if mem.lastwhy == w0 and not mem.laststop:  # why_idle's own idle: event counts as the one
            sink.event("idle: tick said STOP but no STOP file; treated as blocked")
            mem.laststop = True
        return "IDLE"
    if "AUTOPILOT: WORKED" in res.out:
        mem.lastpk, mem.pkn, mem.laststop = "", 0, False
        return "WORKED"
    why_idle(mem, root, sink, res.raw, res.out, pks)
    return "IDLE"
