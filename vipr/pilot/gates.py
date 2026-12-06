# ruff: noqa: E501
"""Gate helpers: port of perms.sh, permgate.sh, ready.sh, the starved detector, due.sh (claude-workflow/skills/pilot).

Same files under .autopilot/, same output lines, same edge cases. Each helper takes the project root; none reads the process cwd.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from .sched import pick
from .state import build_state
from .todo import _ITEM_HDR, _ITEM_NUM, _STEP_A, _STEP_B, parse

ALLOW_BASE = Path(__file__).resolve().parents[2] / "claude-workflow" / "skills" / "pilot" / "allow.base"
_RUNNERS = {"node", "python3", "uv", "npx", "bash", "tsx"}
# shortcut: shell builtins/keywords bash's `command -v` accepts, hardcoded subset; extend when a builtin-led token is missed.
_BUILTINS = {"cd", "echo", "export", "source", "eval", "exec", "set", "unset", "test", "type", "alias", "if", "for", "while", "case", "read", "trap", "wait"}
_ITEM_A = re.compile(r"^[0-9]+\. \[.\] \*\*#")


def _lines(p: Path) -> list[str]:
    with contextlib.suppress(OSError):
        return p.read_text(errors="replace").split("\n")
    return []


def _git(root: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    except OSError:
        return ""
    return r.stdout if r.returncode == 0 else ""


# -- perms -------------------------------------------------------------------------------------

def _ind(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def block(root: Path, n: str, letter: str) -> list[str]:
    """Step line + following lines indented deeper (the awk walk shared by perms.sh and permgate.sh)."""
    tl = root / "todo.md"
    if not tl.is_file():
        return []
    item_re = re.compile(r"^[0-9]+\. \[.\] \*\*#" + re.escape(n) + r"([^0-9]|$)")
    step_a = re.compile("^ *" + re.escape(letter) + r"\. \[")
    step_b = re.compile(r"^ *- \[.\] \*\*" + re.escape(letter) + r"\.")
    out: list[str] = []
    item = inb = False
    si = 0
    for ln in tl.read_text(errors="replace").split("\n"):
        if inb and (_ITEM_A.match(ln) or not ln.strip() or _ind(ln) <= si):
            break
        if inb:
            out.append(ln)
            continue
        if item_re.match(ln):
            item = True
            continue
        if _ITEM_A.match(ln):
            item = False
        if item and (step_a.match(ln) or step_b.match(ln)):
            inb, si = True, _ind(ln)
            out.append(ln)
    return out


def _isfile(s: str) -> bool:
    return s.endswith((".mjs", ".js", ".sh", ".py", ".ts"))


def _isrun(s: str) -> bool:
    return s.endswith((".mjs", ".js", ".sh", ".py"))


def _ispath(s: str) -> bool:
    return "/" in s or _isfile(s)


def _exists(root: Path, c: str) -> bool:
    if "/" in c:
        p = root / c
        return p.is_file() and os.access(p, os.X_OK)
    return c in _BUILTINS or shutil.which(c) is not None


def _rules(root: Path, lines: list[str]) -> list[str]:
    toks: list[tuple[bool, str]] = []
    for ln in lines:
        force = "Blocked:" in ln and "denied" in ln
        for t in re.findall(r"`[^`]*`", ln):
            t = t[1:-1]
            if t:
                toks.append((force, t))
    sdir = ""  # dir of the first "interp dir/script" token, for bare script names
    for _, t in toks:
        w = t.split()
        if w and w[0] in _RUNNERS and len(w) > 1 and "/" in w[1]:
            sdir = w[1].rsplit("/", 1)[0] + "/"
            break
    rules: list[str] = []
    for force, t in toks:
        w = t.split()
        if not w:
            continue
        c = w[0]
        if not re.fullmatch(r"[A-Za-z0-9_./-]+", c):
            continue
        if len(w) == 1 and "/" in c:  # file path alone
            continue
        if len(w) == 1 and _isrun(c):  # bare script: resolve to sibling dir
            if not sdir:
                continue
            i = "python3" if c.endswith(".py") else "bash" if c.endswith(".sh") else "node"
            rules.append(f"{i} {sdir}{c}")
            continue
        if not (force or _exists(root, c) or c in _RUNNERS or _isrun(c)):
            continue
        if c == "uv" and w[1:2] == ["run"]:
            rules.append(f"uv run {w[2]}" if len(w) > 2 and _ispath(w[2]) else "uv run")
        elif c in _RUNNERS and len(w) > 1 and _ispath(w[1]):
            rules.append(f"{c} {w[1]}")
        else:
            rules.append(c)
    return rules


def _bash(rules: list[str]) -> list[str]:
    return list(dict.fromkeys(f"Bash({r} *)" for r in rules))


def perms_text(root: Path, text: str) -> list[str]:
    """`perms.sh --text`: every rule for the backticked tokens of `text`, no allowlist filter."""
    return _bash(_rules(root, text.rstrip("\n").split("\n"))) if text.strip("\n") else []


def _allow_patterns(root: Path, base: bool) -> list[str]:
    pats = [p for p in (_lines(ALLOW_BASE) if base else []) + _lines(root / ".autopilot" / "allow.txt") if p]
    for f in ("settings.json", "settings.local.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):
            pats += [p for p in json.loads((root / ".claude" / f).read_text())["permissions"]["allow"] if isinstance(p, str) and p]
    return pats


def allowed(root: Path, c: str, base: bool = False) -> bool:
    """True when an allowlist (allow.base if `base`, .autopilot/allow.txt, .claude/settings{,.local}.json) covers `Bash(c *)`.
    shortcut: why_idle's advice text (loop.py) passes base=False as the bash driver did: allow.base covers pytest/grep, the text still names them."""
    for p in _allow_patterns(root, base):
        if not (p.startswith("Bash(") and p.endswith(")")):
            continue
        b = p[5:-1].replace(":*", " *", 1)
        if (b.endswith("*") and f"{c} ".startswith(b[:-1])) or b == c:
            return True
    return False


def perms(root: Path, step_id: str) -> list[str]:
    """`perms.sh <id>`: Bash rules a todo.md step needs that no allowlist covers. id: "#192 c" | "192c" | "#192c"."""
    k = step_id.replace("#", "").replace(" ", "")
    m = re.match(r"[0-9]*", k)
    n = m.group(0) if m else ""
    letter = k[len(n):]
    if not n or not letter or not (root / "todo.md").is_file():
        return []
    b = block(root, n, letter)
    if not b:
        return []
    rules = _rules(root, b)
    return list(dict.fromkeys(f"Bash({r} *)" for r in rules if not allowed(root, r, True)))


# -- permgate ----------------------------------------------------------------------------------

def _workspace_trusted(root: Path, home: Path | None = None) -> bool:
    """False only when ~/.claude.json is readable and projects[<root>].hasTrustDialogAccepted is explicitly false.
    Missing file / entry / key / unreadable JSON -> True (unknown is not evidence; avoids false alarms for never-opened dirs)."""
    try:
        d = json.loads(((home or Path.home()) / ".claude.json").read_text())
        return d["projects"][str(root.resolve())]["hasTrustDialogAccepted"] is not False
    except (OSError, ValueError, KeyError, TypeError):
        return True


def trust_gate(root: Path, home: Path | None = None) -> str:
    """Gate line when Claude Code would ignore .claude/settings.json allow rules (untrusted workspace), else ''."""
    if _workspace_trusted(root, home):
        return ""
    return f"workspace not trusted: run claude once in {root.resolve()} and accept the dialog"


def permgate(root: Path, today: str, now: int) -> list[str]:
    """`permgate.sh`: write .autopilot/gates/<N>-<l>.md per queued / failed-review step needing rules; "gated <id>" per new packet.
    An untrusted workspace adds one leading trust line."""
    tg = trust_gate(root)
    return ([tg] if tg else []) + _permgate(root, today, now)


def _permgate(root: Path, today: str, now: int) -> list[str]:
    if not (root / "todo.md").is_file():
        return []
    try:
        st = build_state(root, today, now)
    except Exception:
        return []
    ids = [(q["id"], "q") for q in st.get("queue") or []] + [(q["id"], "b") for q in st.get("blocked") or [] if q.get("why") == "failed review"]
    names: dict[str, str] = {}
    for q in (st.get("queue") or []) + (st.get("blocked") or []):
        names.setdefault(q["id"], q.get("name") or "")
    out: list[str] = []
    for sid, kind in ids:
        k = sid.replace("#", "").replace(" ", "")
        n = re.match(r"[0-9]*", k).group(0)  # type: ignore[union-attr]
        letter = k[len(n):]
        if not n or not letter:
            continue
        g = root / ".autopilot" / "gates" / f"{n}-{letter}.md"
        if g.exists():
            continue
        b = block(root, n, letter)
        blk = next((ln for ln in b if re.search(r"Blocked:.*denied", ln)), "")
        if kind == "b" and not blk:
            continue
        rules = perms(root, sid)
        if not rules:
            continue
        ev = blk or next((ln for ln in b if "Test:" in ln), "") or (b[0] if b else "")
        ev = ev.lstrip()
        g.parent.mkdir(parents=True, exist_ok=True)
        ask = ",".join(rules).replace(",", ", ")
        body = f"---\nkind: permission\nstep: {sid}\nask: Step {sid} {names.get(sid, '')} needs: {ask}. Allow for autopilot?\nrules:\n"
        body += "".join(f"  - {r}\n" for r in rules)
        body += f"evidence: {ev}\nrecommend: allow\n" + ("retry: yes\n" if kind == "b" else "") + "---\n"
        g.write_text(body)
        out.append(f"gated {sid}")
    return out


# -- ready -------------------------------------------------------------------------------------

def _items(root: Path) -> list[tuple[str, bool, str, str, list[str]]]:
    """Per top-level item: (N, done, title, tests joined, step letters); the former awk program of ready."""
    tl = root / "todo.md"
    if not tl.is_file():
        return []
    res: list[tuple[str, bool, str, str, list[str]]] = []
    n = title = ""
    top = is_open = False
    steps: list[str] = []
    tests: list[str] = []

    def flush() -> None:
        if n != "":
            res.append((n, top or (bool(steps) and not is_open), title, " ".join(tests), list(steps)))

    for ln in tl.read_text(errors="replace").split("\n"):
        m = _ITEM_NUM.match(ln) or _ITEM_HDR.match(ln)
        if m:
            flush()
            n, is_open, steps, tests = m.group(1)[1:], False, [], []
            if ln.startswith("#"):
                top = False
                title = re.sub(r"^#+ .*#[0-9]+ *[—-]* *", "", ln, count=1)
            else:
                f = ln.split()
                top = len(f) > 1 and f[1] == "[x]"
                title = re.sub(r"^[^*]*\*\*", "", ln, count=1)
                title = re.sub(r"\*\*.*", "", title, count=1)
                title = re.sub(r"^#[0-9]+ *[—-]+ *", "", title, count=1)
            continue
        if ln.startswith("#"):
            flush()
            n = ""
            continue
        if n == "":
            continue
        sm = _STEP_A.match(ln)
        if sm:
            let, st = sm.group(1), sm.group(2)
        else:
            sm = _STEP_B.match(ln)
            let, st = (sm.group(2), sm.group(1)) if sm else ("", "")
        if sm:
            steps.append(let)
            if st != "x":
                is_open = True
            continue
        if re.match(r"^ +Test:", ln):
            tests.append(re.sub(r"^ +Test: *", "", ln, count=1))
    flush()
    return res


def _last_result(root: Path, sid: str) -> str:
    """Latest outcomes.jsonl `.result` for `sid`; "" when none or the file is not valid JSON lines (jq -s fails)."""
    r = ""
    try:
        for ln in (root / ".autopilot" / "outcomes.jsonl").read_text().split("\n"):
            if ln.strip():
                o = json.loads(ln)
                if isinstance(o, dict) and o.get("id") == sid:
                    r = o.get("result") or ""
    except (OSError, ValueError):
        return ""
    return r if isinstance(r, str) else ""


def ready(root: Path) -> list[str]:
    """`ready.sh`: one line per state change; announced "<id> test|ship" pairs are remembered in .autopilot/ready.seen."""
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    q, dn, seen_f = a / "deliver.queue", a / "deliver.done", a / "ready.seen"
    seen_f.touch()
    dirty = _git(root, "status", "--porcelain", "--", ".", ":!.autopilot").strip()
    try:
        ahead = int(_git(root, "rev-list", "--count", "main..HEAD").strip() or 0)
    except ValueError:
        ahead = 0
    later = set(_lines(a / "ready.later"))
    out: list[str] = []
    for n, done, title, tests, steps in _items(root):
        if not done:
            continue
        sid = f"#{n}"
        if sid in later:
            continue
        seen = set(_lines(seen_f))
        if f"{sid} test" not in seen:
            with seen_f.open("a") as f:
                f.write(f"{sid} test\n")
            out.append(f"ready to test {sid} {title}: {tests[:200]}")
            if sid not in set(_lines(q)) | set(_lines(dn)):
                with q.open("a") as f:
                    f.write(sid + "\n")
            continue
        if f"{sid} ship" in seen:
            continue
        if dirty or ahead <= 0:
            continue
        if any(_last_result(root, sid + s) in ("review", "rejected") for s in steps):
            continue
        with seen_f.open("a") as f:
            f.write(f"{sid} ship\n")
        out.append(f"ready to ship {sid} {title}: ask commit / push / merge / deploy preview")
    return out

DELIVER_CMD = [sys.executable, "-c", "import sys; from vipr.pilot.cli import main; sys.exit(main(sys.argv[1:]))", "deliver"]


def drain(root: Path, skill_dir: Path) -> list[subprocess.Popen]:
    """`drain`: run `vipr pilot deliver` once per queued id in the background; ids move to deliver.done."""
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    q, dn = a / "deliver.queue", a / "deliver.done"
    q.touch()
    dn.touch()
    procs: list[subprocess.Popen] = []
    for sid in _lines(q):
        if sid and sid not in set(_lines(dn)):
            with dn.open("a") as f:
                f.write(sid + "\n")
            with contextlib.suppress(OSError):
                procs.append(subprocess.Popen(
                    [*DELIVER_CMD, sid], cwd=root,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ))
    q.write_text("")
    return procs


# -- starved -----------------------------------------------------------------------------------

def starved(root: Path, state: dict) -> list[str]:
    """Starved detector: free slots left after running+picked while steps are blocked -> up to `free` rows `<id>|<name>|<kind>|unlocks N`.
    Rank: most unlocks first, then gated/needs-user before failed review."""
    # shortcut: unlocks = blocked steps in the same #N whose why is "waits on <letter>"; upgrade for cross-task deps.
    tl = root / "todo.md"
    steps = {s.id: s for it in parse(tl.read_text() if tl.is_file() else "", "", root=root) for s in it.steps}
    try:
        free = state["slots"] - len(state["running"]) - len(pick(state, steps, root))
        blocked = state["blocked"]
        if free <= 0:
            return []
        cand = []
        for b in blocked:
            why = b["why"]
            if why.startswith(("waits on", "not before", "inline")):
                continue
            k = b["id"].split(" ")
            kind = "retry" if why == "failed review" else "approve" if why.startswith("gated") and not why.startswith("gated (needs:") else "unblock"
            nm = f"{b['name']}: {why}" if why.startswith("gated (needs:") else b["name"]  # Accept can't fix a missing dep: the why is the question
            n = sum(1 for x in blocked if x["id"].split(" ")[0] == k[0] and x["why"] == "waits on " + (k[1] if len(k) > 1 else ""))
            cand.append((b["id"], nm, kind, n))
    except (KeyError, TypeError, AttributeError):
        return []
    cand.sort(key=lambda c: (-c[3], 1 if c[2] == "retry" else 0))
    return [f"{i}|{nm}|{kd}|unlocks {n}" for i, nm, kd, n in cand[: max(free, 0)]]


# -- due ---------------------------------------------------------------------------------------

_SENSORS = {"index": "on-head-change", "code": "on-head-change", "ci": "on-head-change", "self": "daily", "todo": "daily",
            "page": "daily", "live": "daily", "analytics": "daily", "deps": "weekly", "learn": "weekly"}
_YIELD = {"min_outcomes": 5, "low": 0.2, "high": 0.6}


def _jobj(p: Path) -> dict:
    try:
        o = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    return o if isinstance(o, dict) else {}


def _day(s: str) -> int:
    return datetime.date.fromisoformat(s).toordinal()


def _alive(u: str) -> bool:
    # shortcut: http(s) only, 2s timeout, follows redirects (curl -sf does not); upgrade if a non-http ui.url appears.
    if not u.startswith(("http://", "https://")):
        return False
    try:
        with urllib.request.urlopen(u, timeout=2):
            return True
    except (OSError, ValueError):
        return False


def due(root: Path, skill_dir: Path) -> list[str]:
    """`due.sh`: sensor names whose cooldown expired (SKILL.md step 4 cooldown + 7a yield multiplier). DUE_TODAY overrides today."""
    a = root / ".autopilot"
    c, s = _jobj(a / "config.json"), _jobj(a / "state.json")
    url = c.get("url") or ""
    if not url:
        ui = _lines(a / "ui.url")
        if ui and ui[0] and _alive(ui[0]):
            url = ui[0]
    head = _git(root, "rev-parse", "HEAD").strip()
    today = os.environ.get("DUE_TODAY") or datetime.date.today().isoformat()  # noqa: DTZ011
    sens = c["sensors"] if c.get("sensors") is not None else _SENSORS
    y = c["yield"] if c.get("yield") is not None else _YIELD
    last_all, yields = s.get("last") or {}, s.get("yield") or {}
    out: list[str] = []
    for k, mode in sens.items():
        if k in ("index", "learn") or (k in ("page", "live") and not url):
            continue
        last = last_all.get(k) or ""
        if last == "":
            hit = True
        elif mode == "on-head-change":
            hit = last != head
        else:
            yy = yields.get(k) or {}
            m = 1.0
            # shortcut: a yield config missing min_outcomes/low/high falls back to "no multiplier"/defaults, not jq's null compares.
            if (yy.get("n") or 0) >= y.get("min_outcomes", 5):
                ema = yy.get("ema")
                m = 4.0 if ema is None or ema < y.get("low", 0.2) else 0.5 if ema > y.get("high", 0.6) else 1.0
            cool = max((7 if mode == "weekly" else 1) * m, 1)
            try:
                hit = _day(today) - _day(last) >= cool
            except (ValueError, TypeError):
                break  # jq errors on a bad date and stops the stream
        # only sensors with a script or md (repo override or shared), else sense() fails and k stays due forever
        if hit and any((d / "sensors" / f"{k}{e}").exists() for d in (a, skill_dir) for e in (".sh", ".md")):
            out.append(k)
    return out
