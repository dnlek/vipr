# ruff: noqa: E501
"""`vipr pilot`: port of the former bash driver's option parser, subcommands and run loop."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import gates
from .claude import ClaudeHarness
from .limits import pct, reset_in
from .loop import SKILL_DIR, Config, LoopMemory, _today, _usage, claude_cmd, clear_slots, pass_once
from .ports import ClaudeHubFrontend, EventsLog, Frontend, Harness, Sink
from .release import ci_init, deliver, stack
from .sched import pick
from .sense import SenseError, gitscan, sense
from .state import build_state
from .todo import parse as parse_todo
from .upkeep import reorder, tidy
from .view import board, hubline, lanes, ui

USAGE = """Usage: vipr pilot [hub|loop|init|status|tasks|state|ui|migrate|chat|hubline|board|starved|banner] [options] [project-dir]   (dir defaults to CWD)
       vipr pilot sense <name>|reorder|tidy|gitscan [project-dir]   one-shot helpers (print what the loop would log)
       vipr pilot claim <id> [--session S]|release <id>|claims [project-dir]   task claims (backend: claims.backend in .autopilot/config.json)
       vipr pilot agy "<id>" [--model M] [project-dir]   run one todo step with `agy -p` (skipped under agy.min_quota_pct, default 10)
       vipr pilot commit-own <id> -m MSG [project-dir]   stage only the claimed step's Files: (+ todo.md), refuse on other claims' staged paths, commit
       vipr pilot sched|stack|ci-init [--force]|deliver <id> [project-dir]   picker, stacks, CI workflow, commit packet

  init                  create .autopilot/ with defaults
  status                print open steps, gates, usage
  tasks [--watch]       pipeline view: slots, queue, blocked, gates (no LLM, instant); --watch redraws every 2s
  state                 print raw pipeline state JSON
  banner                SessionStart hook output: {"systemMessage": banner} (hub/chat pass it via --settings)
  hubline               one-line hub statusline (+ lanes, hint)
  board                 write .autopilot/board.html (Artifact board), print its path
  starved               candidates for /approve when no step is runnable: <id>|<name>|<kind>|unlocks N
  ui [--port N]         serve the live pipeline view over http (prints URL with key; default port 8787)
  migrate [--create [--yes]|--rewrite [--apply]]  dry run: map todo.md #ids to issues
  hub (default)         always-on remote-control session + background tick loop: events stream into it,
                        type there (phone ok) to /todo, /design, /approve; exit it to stop [HUB_MODEL=sonnet] [HUB_COMPACT_PCT=30]
  chat                  open a session any time (remote-control, phone-reachable): /todo to add work, /design to design
  loop                  plain tick loop, no session. Stop: touch .autopilot/STOP
                        Run one tick past a usage cap: touch .autopilot/FORCE (or /tick force)

Options (each overrides the env var in brackets):
  --branch current|daily  current: work on the checked-out branch (default); daily: switch to autopilot/<date> [BRANCH]
  --on-idle quit|repl|ask|wait  when nothing to do (default ask) [ON_IDLE]
  --once                  single tick (with loop) [ONCE=1]
  --rc[=NAME]             remote control session name (default on, name autopilot-<dir>) [RC=1|NAME]
  --no-rc                 local-only sessions [RC=0]
  --continue              resume the last claude session in this folder in those sessions [CONT=1]
  --five-cap PCT          pause until reset at this % of the 5h window (default 80) [FIVE_CAP]
  --week-cap PCT          same for the weekly window (default 85) [WEEK_CAP]
  --idle-sleep SEC        poll interval with --on-idle wait (default 3600) [IDLE_SLEEP]
  --limit-sleep SEC       sleep after a usage-limit error (default 1800) [LIMIT_SLEEP]
  --model NAME            tick model (default haiku) [MODEL]
  --budget USD            per-tick budget (default 1.5) [TICK_BUDGET]
  -h, --help              this text
"""

_VALUED = {
    "--branch": ("branch", str), "--on-idle": ("on_idle", str), "--five-cap": ("five_cap", float),
    "--week-cap": ("week_cap", float), "--idle-sleep": ("idle_sleep", int), "--limit-sleep": ("limit_sleep", int),
    "--model": ("model", str), "--budget": ("budget", float),
}  # fmt: skip
_SUBS = {"init", "status", "tasks", "state", "ui", "migrate", "chat", "hub", "hubline", "board", "starved", "banner"}
_LIMIT_RE = re.compile(r"usage limit|rate limit|limit reached|overloaded", re.I)


class UsageError(Exception):
    pass


def parse(argv: list[str]) -> tuple[str, Config, dict]:
    """(sub, cfg, extra) with extra = watch/port/mig/idle_set/help; sub "" means plain loop."""
    cfg, sub, plain = Config(), "", False
    ex: dict = {"watch": False, "port": None, "mig": [], "idle_set": bool(os.environ.get("IDLE_SLEEP")), "help": False}
    d, i = ".", 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            ex["help"] = True
            return sub, cfg, ex
        if a in _SUBS:
            sub = a
        elif a == "loop":
            plain = True
        elif a == "--watch":
            ex["watch"] = True
        elif a == "--once":
            cfg.once = True
        elif a in ("--create", "--yes", "--rewrite", "--apply"):
            ex["mig"].append(a)
        elif a == "--no-rc":
            cfg.rc = ""
        elif a == "--rc":
            cfg.rc = "1"
        elif a.startswith("--rc="):
            cfg.rc = a[5:] or "1"
        elif a == "--continue":
            cfg.cont = True
        elif a == "--port" or a in _VALUED:
            if i + 1 >= len(argv):
                raise UsageError(f"{a} needs a value")
            v = argv[i + 1]
            if a == "--port":
                ex["port"] = v
            else:
                attr, typ = _VALUED[a]
                try:
                    setattr(cfg, attr, typ(v))
                except ValueError:
                    raise UsageError(f"{a}: bad value {v!r}") from None
                if attr == "idle_sleep":
                    ex["idle_set"] = True
            i += 1
        elif a.startswith("-"):
            raise UsageError(f"unknown option {a}")
        else:
            d = a
        i += 1
    cfg.root = Path(d)
    if not sub and not plain:
        sub = "hub"
    if cfg.once and sub in ("hub", "chat"):
        raise UsageError("--once runs one tick: use vipr pilot loop --once")
    return sub, cfg, ex


def _say(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def force_sleep(root: Path, n: int, sleep: Callable[[float], None]) -> None:
    """:133 sleep up to n s, stopping early on FORCE or STOP."""
    a, i = root / ".autopilot", 0
    while i < n and not (a / "FORCE").exists() and not (a / "STOP").exists():
        sleep(5)
        i += 5


def wake_sleep(root: Path, n: int, sleep: Callable[[float], None]) -> None:
    """:134 sleep up to n s, stopping early on WAKE or STOP; WAKE is consumed."""
    a, i = root / ".autopilot", 0
    while i < n and not (a / "WAKE").exists() and not (a / "STOP").exists():
        sleep(5)
        i += 5
    (a / "WAKE").unlink(missing_ok=True)


def _gates(a: Path) -> list[Path]:
    return sorted((a / "gates").glob("*.md"))


def _session(cfg: Config, prompt: str | None = None) -> None:
    """:30 session(): interactive claude (remote control opt-in); exits itself once a skill touches session.done."""
    a = cfg.root / ".autopilot"
    done = a / "session.done"
    done.unlink(missing_ok=True)
    from .hub import banner_settings

    cmd = claude_cmd(cfg, "--settings", banner_settings(), *([prompt] if prompt else []))
    tty = Path("/dev/tty")
    p = subprocess.Popen(cmd, cwd=cfg.root, stdin=tty.open() if tty.exists() else None)
    stop = threading.Event()

    def watch() -> None:
        while not stop.is_set() and p.poll() is None:
            if done.exists():
                time.sleep(4)
                p.terminate()
                return
            time.sleep(2)

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    p.wait()
    stop.set()
    done.unlink(missing_ok=True)


class _Spy:
    """Records whether the harness ran this pass and its last output (the bash `$out`)."""

    def __init__(self, inner: Harness) -> None:
        self.inner, self.called, self.res = inner, False, None

    def run(self, prompt, **kw):
        self.called = True
        self.res = self.inner.run(prompt, **kw)
        return self.res


def _pilot_files() -> list[Path]:
    return sorted(Path(__file__).parent.glob("*.py"))


def _mtime() -> float:
    return max((p.stat().st_mtime for p in _pilot_files()), default=0.0)


def _reexec() -> None:
    os.environ["AP_RELOAD"] = "1"
    os.execv(sys.executable, [sys.executable, "-m", "vipr.cli", "pilot", *sys.argv[1:]])


def _syntax_ok() -> bool:
    try:
        for p in _pilot_files():
            compile(p.read_text(), str(p), "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    return True


def run(
    cfg: Config,
    harness: Harness,
    sink: Sink,
    *,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = _say,
    session: Callable[[str | None], None] | None = None,
    execv: Callable[..., None] | None = None,
    reexec: Callable[[], None] = _reexec,
    idle_set: bool = False,
    frontend: Frontend | None = None,
) -> int:
    """The `loop()` body (:172-268). Returns the process exit code."""
    if frontend is None and cfg.hub:
        frontend = ClaudeHubFrontend(cfg.root)
    root = cfg.root
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    pidf = a / "loop.pid"
    me = os.getpid()
    if not os.environ.get("AP_RELOAD"):  # single loop: a live pid that is not us -> refuse
        try:
            op = int(pidf.read_text().strip())
        except (OSError, ValueError):
            op = 0
        if op and op != me:
            try:
                os.kill(op, 0)
            except OSError:
                op = 0
            if op:
                sink.event(f"loop already running (pid {op})")
                return 0
    pidf.write_text(f"{me}\n")
    session = session or (lambda p: _session(cfg, p))
    execv = execv or os.execvp
    spy, mem = _Spy(harness), LoopMemory()
    m0, mbad, lastg = _mtime(), 0.0, ""
    try:
        while not (a / "STOP").exists():
            m = _mtime()  # reload_check: between passes only; a bad edit keeps the old code, one event
            if m != m0:
                if _syntax_ok():
                    sink.event("reload: vipr/pilot changed")
                    reexec()
                if m != mbad:
                    sink.event("reload skipped: syntax error")
                    mbad = m
            spy.called, spy.res = False, None
            r = pass_once(cfg, spy, sink, mem)
            if r == "STOP":
                break
            if r == "IDLE" and not spy.called:  # paused at a usage cap (:176-184)
                now = int(time.time())
                usage = _usage(a)
                for key, cap in (("five_hour", cfg.five_cap), ("seven_day", cfg.week_cap)):
                    u = pct(usage, key, now)
                    if u >= cap:
                        say(f"paused: {key} usage {u:g}% >= cap {cap:g}%; sleeping {reset_in(usage, key, now) // 60} min until reset")
                        break
                else:
                    continue  # defensive: no cap hit (e.g. FORCE raced); retry
                if cfg.once:
                    return 0
                force_sleep(root, reset_in(usage, key, now), sleep)
                continue
            out = spy.res.out if spy.res else ""
            last = (out.rstrip("\n").split("\n") or [""])[-1]
            say(f"▶ {last}")
            if _LIMIT_RE.search(out):
                sleep(cfg.limit_sleep)
            elif "AUTOPILOT: STOP" in out:  # blocked step, not a real stop
                sleep(cfg.idle_sleep if idle_set else 60)
            elif r == "WORKED":
                sleep(5)
            else:
                gates = _gates(a)
                if cfg.on_idle == "wait":
                    if cfg.hub and frontend:  # tell the hub once per distinct gate set, then sleep until WAKE or IDLE_SLEEP
                        later = set()
                        if (a / "gates.later").is_file():
                            later = {ln.split(" ")[0].removesuffix(".md") for ln in (a / "gates.later").read_text().splitlines()}
                        items = []
                        for g in gates:
                            for ln in g.read_text().splitlines():
                                if ln.startswith("kind:"):
                                    if g.stem not in later:
                                        items.append(f"{g.name}:{ln}")
                                    break
                        gs = "\n".join(items)
                        if gs and gs != lastg:
                            frontend.gates(items)
                        lastg = gs
                        wake_sleep(root, cfg.idle_sleep if idle_set else 900, sleep)
                    else:
                        sleep(cfg.idle_sleep)
                elif cfg.on_idle == "ask":
                    if any(re.search(r"^kind: *design", g.read_text(), re.M) for g in gates):
                        say("● design needed: opening /design; exits when done, then ticks resume")
                        session("/design")
                    elif gates:
                        say("● blocked: opening /approve; exits when all gates are decided, then ticks resume")
                        session("/approve")
                    elif _starved(root):
                        say("● starved: opening /approve; exits when decided, then ticks resume")
                        session("/approve")
                    else:
                        say("✓ idle: nothing to do")
                        break
                    if _gates(a):
                        say("gates still open; stopping")
                        break
                elif cfg.on_idle == "repl":
                    say("idle")
                    if gates or _starved(root):
                        os.chdir(root)
                        execv("claude", claude_cmd(cfg, "/approve"))
                    break
                else:
                    say("idle: nothing to do (--on-idle ask|wait|repl)")
                    break
            if cfg.once:
                break
            if spy.res is not None and spy.res.rc != 0:
                sleep(60)
    finally:
        clear_slots(root)
        try:
            if pidf.read_text().strip() == str(me):
                pidf.unlink()
        except OSError:
            pass
    return 0


def _starved(root: Path) -> str:
    """starved rows (blocked steps, no runnable one); '' when none."""
    return "\n".join(gates.starved(root, build_state(root, _today(), int(time.time()))))


def _bash_view(cfg: Config, sub: str, ex: dict) -> int:
    # shortcut: migrate still shells out to migrate.sh; port when the issues skill moves to Python
    root = cfg.root.resolve()
    if sub == "ui":
        return ui(root, int(ex["port"]) if ex["port"] else 8787)
    if sub == "migrate":
        return subprocess.run(["bash", str(SKILL_DIR.parent / "issues" / "migrate.sh"), *ex["mig"]], cwd=root).returncode

    def board() -> str:
        color = sys.stdout.isatty() or bool(os.environ.get("FORCE_COLOR"))
        st = build_state(root, _today(), int(time.time()))
        return lanes(st, width=int(os.environ.get("COLUMNS") or 40), now=int(time.time()), color=color)

    if not ex["watch"]:
        print(board(), end="")
        return 0
    print("\x1b[?25l\x1b[2J", end="", flush=True)
    try:
        while True:
            print(f"\x1b[H{board()}\x1b[J", end="", flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
    finally:
        print("\x1b[?25h", end="", flush=True)


def _upkeep(argv: list[str]) -> int | None:
    """`vipr pilot sense <name>|reorder|tidy|gitscan [project-dir]`: print what the old script printed; None = not one of these."""
    if not argv or argv[0] not in ("sense", "reorder", "tidy", "gitscan"):
        return None
    cmd, rest = argv[0], argv[1:]
    if cmd == "sense":
        if not rest:
            print("usage: vipr pilot sense <name> [project-dir]", file=sys.stderr)
            return 2
        name, rest = rest[0], rest[1:]
    root = Path(rest[0] if rest else ".")
    if cmd == "sense":
        try:
            res = sense(root, SKILL_DIR, name)
            # sense only writes .autopilot/sense/<name>.json; planning into todo.md is the tick's step 5, so say that
            if res.startswith("static") and res != "static 0":
                res += f" (written to .autopilot/sense/{name}.json, not planned: todo.md unchanged)"
            print(res)
        except (SenseError, OSError, ValueError) as e:
            print(str(e), file=sys.stderr)
            return 1
        return 0
    out = {"reorder": reorder, "tidy": tidy, "gitscan": gitscan}[cmd](root)
    if out or cmd != "gitscan":
        print(out)
    return 0


def _claims(argv: list[str]) -> int | None:
    """`vipr pilot claim <id> [--session S] [dir]` prints claimed|taken; `release <id> [dir]`; `claims [dir]` prints active as JSON."""
    if not argv or argv[0] not in ("claim", "release", "claims"):
        return None
    from . import claims

    cmd, rest = argv[0], argv[1:]
    session = "cli"
    if "--session" in rest:
        i = rest.index("--session")
        if i + 1 >= len(rest):
            print("--session needs a value", file=sys.stderr)
            return 2
        session = rest[i + 1]
        rest = rest[:i] + rest[i + 2 :]
    tid = None
    if cmd != "claims":
        if not rest:
            print(f"usage: vipr pilot {cmd} <id> [project-dir]", file=sys.stderr)
            return 2
        tid, rest = rest[0], rest[1:]
    root = Path(rest[0] if rest else ".")
    try:
        if cmd == "claim":
            print("claimed" if claims.claim(root, tid, session) else "taken")
            return 0
        if cmd == "release":
            claims.release(root, tid)
            return 0
        print(json.dumps(claims.active(root), ensure_ascii=False))
    except (claims.ClaimError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def _agy(argv: list[str]) -> int | None:
    """`vipr pilot agy <id> [--model M] [dir]` runs the step with `agy -p`, prints the result as JSON; exit 0 ok, 1 failed, 2 usage/unknown id."""
    if not argv or argv[0] != "agy":
        return None
    from . import agy
    from .todo import parse as _parse

    rest, model = argv[1:], None
    if "--model" in rest:
        i = rest.index("--model")
        if i + 1 >= len(rest):
            print("--model needs a value", file=sys.stderr)
            return 2
        model = rest[i + 1]
        rest = rest[:i] + rest[i + 2 :]
    if not rest:
        print('usage: vipr pilot agy "<id>" [--model M] [project-dir]', file=sys.stderr)
        return 2
    tid, root = rest[0], Path(rest[1] if len(rest) > 1 else ".")
    try:
        items = _parse((root / "todo.md").read_text(), _today(), root=root)
    except OSError as e:
        print(str(e), file=sys.stderr)
        return 2
    step = next((s for it in items for s in it.steps if s.id == tid), None)
    if step is None:
        print(f"unknown step {tid}", file=sys.stderr)
        return 2
    cfg = agy._cfg(root)
    model = model or cfg.get("model") or agy._MODEL
    try:
        floor = int(cfg.get("min_quota_pct", 10))
    except (TypeError, ValueError):
        floor = 10
    left = agy.quota(model)
    if left is not None and left < floor:
        res = {"ok": False, "model": model, "report": "", "denied": [],
               "tokens_in": 0, "tokens_out": 0, "error": f"quota {left}%"}
    else:
        res = agy.run_agy(root, step.text, model)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


def _todo_edit(argv: list[str]) -> int | None:
    """`vipr pilot mark <id> <letter> <status> [dir]` / `add <text-file> [dir]`: locked todo.md writes."""
    if not argv or argv[0] not in ("mark", "add"):
        return None
    from . import todo

    cmd, rest = argv[0], argv[1:]
    n = 3 if cmd == "mark" else 1
    if len(rest) < n:
        print("usage: vipr pilot mark <id> <letter> <status> [dir] | add <text-file> [dir]", file=sys.stderr)
        return 2
    root = Path(rest[n] if len(rest) > n else ".")
    try:
        if cmd == "mark":
            if rest[2] not in ("x", " ", "~", "-"):
                print("status must be one of: x, ' ', ~, -", file=sys.stderr)
                return 2
            todo.mark(root, rest[0], rest[1], rest[2])
        else:
            todo.append_item(root, Path(rest[0]).read_text())
    except (KeyError, OSError) as e:
        print(f"{cmd} failed: {e}", file=sys.stderr)
        return 1
    return 0


def _commit_own(argv: list[str]) -> int | None:
    """`vipr pilot commit-own <id> -m MSG [dir]`: stage only the claimed step's Files: (+ todo.md), then commit."""
    if not argv or argv[0] != "commit-own":
        return None
    from . import commit

    rest = argv[1:]
    if "-m" not in rest or rest.index("-m") + 1 >= len(rest) or not rest[:1] or rest[0] == "-m":
        print("usage: vipr pilot commit-own <id> -m MSG [project-dir]", file=sys.stderr)
        return 2
    i = rest.index("-m")
    tid, msg, rest = rest[0], rest[i + 1], rest[1:i] + rest[i + 2 :]
    try:
        commit.commit_own(Path(rest[0] if rest else "."), tid, msg)
    except (commit.CommitError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


def _release(argv: list[str]) -> int | None:
    """`vipr pilot sched|stack|ci-init [--force]|deliver <id> [project-dir]`; None = not one of these."""
    if not argv or argv[0] not in ("sched", "stack", "ci-init", "deliver"):
        return None
    cmd, rest = argv[0], argv[1:]
    force = cmd == "ci-init" and "--force" in rest
    rest = [x for x in rest if x != "--force"]
    sid = ""
    if cmd == "deliver":
        if not rest:
            print("usage: vipr pilot deliver <id> [project-dir]", file=sys.stderr)
            return 2
        sid, rest = rest[0], rest[1:]
    root = Path(rest[0] if rest else ".")
    if cmd == "stack":
        print("\n".join(stack(root)))
    elif cmd == "ci-init":
        rc, msg = ci_init(root, force)
        if msg:
            print(msg, file=sys.stderr)
        return rc
    elif cmd == "deliver":
        rc, msg = deliver(root, sid, SKILL_DIR, attr=os.environ.get("DELIVER_ATTR", ""))
        print(msg, file=sys.stderr if rc == 2 else sys.stdout)
        return rc
    else:
        raw = ""
        with contextlib.suppress(OSError, ValueError):  # shortcut: a closed or tty stdin means "no state piped"
            if stat.S_IFMT(os.fstat(sys.stdin.fileno()).st_mode) in (stat.S_IFIFO, stat.S_IFREG):
                raw = sys.stdin.read()
        state = json.loads(raw) if raw.strip() else build_state(root, _today(), int(time.time()))
        tl = root / "todo.md"
        steps = {s.id: s for it in parse_todo(tl.read_text() if tl.is_file() else "", _today(), root=root) for s in it.steps}
        for sid in pick(state, steps, root):
            print(sid)
    return 0


def main(argv: list[str], *, harness: Harness | None = None, sleep: Callable[[float], None] = time.sleep, **kw) -> int:
    if (rc := _upkeep(argv)) is not None:
        return rc
    if (rc := _claims(argv)) is not None:
        return rc
    if (rc := _agy(argv)) is not None:
        return rc
    if (rc := _commit_own(argv)) is not None:
        return rc
    if (rc := _todo_edit(argv)) is not None:
        return rc
    if (rc := _release(argv)) is not None:
        return rc
    try:
        sub, cfg, ex = parse(argv)
    except UsageError as e:
        print(str(e), file=sys.stderr)
        if "needs a value" not in str(e):
            print(USAGE, file=sys.stderr)
        return 2
    if ex["help"]:
        print(USAGE, end="")
        return 0
    if not cfg.root.is_dir():
        return 1
    if sub == "banner":
        from .banner import banner

        print(json.dumps({"systemMessage": banner(color=False)}, ensure_ascii=False))
        return 0
    if sub == "loop":
        from .banner import show

        show()
    if sub in ("hub", "chat"):
        from . import hub as _hub

        if sub == "chat":
            return _hub.chat(cfg)
        return _hub.hub(cfg, [x for x in argv if x not in _SUBS and x != "loop"], port=ex["port"])
    if sub == "state":
        print(json.dumps(build_state(cfg.root, _today(), int(time.time())), separators=(",", ":"), ensure_ascii=False))
        return 0
    if sub == "hubline":
        print(hubline(cfg.root, int(os.environ.get("HUBLINE_NOW") or time.time())), end="")
        return 0
    if sub == "board":
        print(board(cfg.root, build_state(cfg.root, _today(), int(time.time()))))
        return 0
    if sub == "starved":
        print(_starved(cfg.root))
        return 0
    if sub in ("tasks", "ui", "migrate"):
        return _bash_view(cfg, sub, ex)
    h = harness or ClaudeHarness(cfg.model, cfg.root)
    if sub in ("init", "status"):
        os.chdir(cfg.root)
        tools = ClaudeHarness(cfg.model, cfg.root).tools()
        os.execvp("claude", ["claude", "-p", f"/pilot {sub}", "--model", cfg.model, "--permission-mode", "acceptEdits", "--allowedTools", tools])
    return run(cfg, h, EventsLog(cfg.root, enabled=cfg.hub), sleep=sleep, idle_set=ex["idle_set"], **kw)

