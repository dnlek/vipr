# ruff: noqa: E501
"""Views: `tasks` (was lanes.sh), `hubline`, `board`, `ui` (ports of the bash/py views)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .gates import trust_gate
from .loop import _today
from .state import build_state

_ANSI = {"r": "31", "g": "32", "y": "33", "d": "2"}


def _n(v) -> str:
    """jq-style number/value text: 25.0 -> 25, None -> null."""
    if v is None:
        return "null"
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


def _age(since: int, now: int) -> str:
    s = now - since
    if s < 0:
        return "0s"
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    return f"{s // 3600}h{s % 3600 // 60}m"


def _bar(label: str, u: dict) -> tuple[str, str]:
    n = int(min(max(u["pct"] // 10, 0), 10))
    c = "r" if u["pct"] >= u["cap"] else "g"
    return c, f"{label}{'█' * n}{'░' * (10 - n)} {_n(u['pct'])}% / cap {_n(u['cap'])}"


def lanes(st: dict, *, width: int = 40, now: int, color: bool = False) -> str:
    slots = st.get("slots") or 0
    run = st.get("running") or []
    q = st.get("queue") or []
    tick = st.get("tick")
    rows: list[tuple[str, str]] = [
        (
            "r" if st.get("stop") else "n",
            ("STOP · " if st.get("stop") else "")
            + (f"tick {_n(tick.get('pid'))}: {tick.get('last') or ''}" if tick else "idle"),
        )
    ]
    for n in range(1, slots + 1):
        if n <= len(run):
            r = run[n - 1]
            desc = f"{_n(r.get('id'))} {_n(r.get('desc'))} {_age(r['since'], now)}"
            rows.append(("g", f"slot {n}  {desc}"))
        else:
            rows.append(("d", f"slot {n}  idle" + ("" if q else ": nothing independent ready")))
    ids = " → ".join(_n(x.get("id")) for x in q) if q else "-"
    rows.append(("n", f"queue {ids}"))
    for b in st.get("blocked") or []:
        rows.append(("y", f"blocked {_n(b.get('id'))} {_n(b.get('why'))}"))
    rel = st.get("releases") or []
    cnt = " · ".join(f"{k} {_n(st.get(k) or 0)}" for k in ("review", "gates", "questions"))
    rows.append(("n", cnt + (f" · releases {','.join(rel)}" if rel else "")))
    u = st.get("usage") or {}
    if u.get("five"):
        rows.append(_bar("5h   ", u["five"]))
    if u.get("week"):
        rows.append(_bar("week ", u["week"]))
    out = []
    for c, t in rows:
        if len(t) > width:
            t = t[: width - 1] + "…"
        out.append(f"\033[{_ANSI[c]}m{t}\033[0m" if color and c in _ANSI else t)
    return "".join(x + "\n" for x in out)



# -- hubline -----------------------------------------------------------------------------------

_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _paint(c: str, text: str) -> str:
    """Always coloured (the statusline is not a tty)."""
    return f"\033[{_ANSI[c]}m{text}\033[0m\n" if c in _ANSI else text + "\n"


def _fmt(s) -> str:
    """Duration: 45s, 3m12s, 1h0m0s."""
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60}s"
    return f"{s // 3600}h{s % 3600 // 60}m{s % 60}s"


def _pgrep() -> bool:
    return subprocess.run(["pgrep", "-f", "[a]utopilot"], capture_output=True).returncode == 0


def _alive(a: Path) -> bool:
    """loop.pid alive (kill -0); no pid file -> pgrep fallback."""
    try:
        txt = (a / "loop.pid").read_text()
    except OSError:
        txt = ""
    if txt:
        try:
            os.kill(int(txt.strip()), 0)
        except (OSError, ValueError):
            return False
        return True
    return _pgrep()


def hubline(root: Path, now: int, *, st: dict | None = None, alive: bool | None = None) -> str:
    """One-line statusline for the hub (+ lanes and hint lines).
    Precedence: STOP file > slots non-empty (working, even with no tick loop) > loop alive + tick process or picked steps
    (tick running) > loop alive + queue (between ticks) > loop alive, nothing runnable (idle) > no tick loop (stopped; test-mandated, so idle is only reachable with a live tick)."""
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    if (a / "STOP").exists():
        return _paint("r", "■ stopped (STOP file: rm .autopilot/STOP)")
    if st is None:
        try:
            st = build_state(root, _today(), now)
        except Exception as e:  # the statusline must never die; the error goes to hubline.err
            with (a / "hubline.err").open("a") as f:
                f.write(f"{e}\n")
            st = {}
    run = st.get("running") or []
    queue = st.get("queue") or []
    blocked = st.get("blocked") or []
    picked = st.get("picked") or []
    tick = st.get("tick") or {}
    u = f"5h {int(((st.get('usage') or {}).get('five') or {}).get('pct') or 0)}%"
    g = st.get("git") or {}
    if g.get("branch"):
        u = f"⎇ {g['branch']}{' ±' + str(g['dirty']) if g.get('dirty') else ''} · {u}"
    ok = sum(1 for d in st.get("done") or [] if d.get("result") is not None)
    nx = queue[0]["id"] if queue else ""
    x = " ".join(p for p in ((f"✓{ok}" if ok else ""), (f"⏭{nx}" if nx else "")) if p)
    x = f" · {x}" if x else ""
    try:
        url = (a / "ui.url").read_text().split("\n", 1)[0]
    except OSError:
        url = ""

    def link(text: str, frag: str = "") -> str:
        if not url:
            return text + "\n"
        return f"\033]8;;{url}{'#' + frag if frag else ''}\033\\{text}\033]8;;\033\\\n"

    def hint() -> str:
        return _paint("d", "stop: touch .autopilot/STOP · wake: touch .autopilot/WAKE · force: touch .autopilot/FORCE · queue: click " + link("⏭").rstrip("\n"))

    def lanes_() -> str:
        rows = run or [{"desc": f"{p.get('id')} {p.get('name') or ''}", "since": p.get("since")} for p in picked]
        out = ""
        for i in range(4 if st.get("slots") is None else st.get("slots")):
            if i < len(rows):
                r = rows[i]
                since = r.get("since")
                out += f"│ {(r.get('desc') or '')[:40]} · {_fmt(now - (now if since is None else since))}\n"
            else:
                out += "│ ·\n"
        if queue:
            top = [
                f'{q["id"]} "{(q.get("name") or "")[:24]}"' + (f" \033[2m({q['meta']})\033[0m" if (q.get("meta") or "?") != "?" else "")
                for q in queue[:2]
            ]
            more = f" · +{len(queue) - 2} more" if len(queue) > 2 else ""
            out += link("⏭ next: " + " · ".join(top) + more, "queue")
        if blocked:
            whys = sorted(b["why"] for b in blocked)
            groups = [(w, whys.count(w)) for w in sorted(set(whys))]
            hints = sorted({"/approve" if w.startswith("gated") else "/unblock" for w in whys if not w.startswith("waits on")})
            out += link(f"⛔ {len(blocked)} blocked: {' · '.join(f'{n} {w}' for w, n in groups)}{' → ' + ' · '.join(hints) if hints else ''}", "blocked")
        return out

    sp = _FRAMES[now % len(_FRAMES)]
    el = f" · {_fmt(now - tick['since'])}" if tick.get("since") is not None else ""
    if run:
        d = (run[0].get("desc") or "")[:30]
        return _paint("y", f"{sp} working · {len(run)} agents · {d}{el} · {u}{x}") + lanes_() + hint()
    if alive if alive is not None else _alive(a):
        if picked or (queue and st.get("tick")):
            la = (tick.get("last") or "")[:40]
            return _paint("y", f"{sp} tick running{el}{' · ' + la if la else ''} · {u}") + lanes_() + hint()
        if queue:  # loop alive between ticks (sleeping until WAKE or its idle timer)
            return _paint("g", f"● between ticks · next: {queue[0]['id']} · {u}") + lanes_() + hint()
        # top blocked reason (most common why; last of equals, like jq max_by) + fix; last tick denial from why-idle
        r, best = "", 0
        for w in sorted({b["why"] for b in blocked}):
            n = sum(1 for b in blocked if b["why"] == w)
            if n >= best:
                r, best = w, n
        try:
            line = (a / "why-idle").read_text().split("\n", 1)[0]
        except OSError:
            line = ""
        w = line.split(" ", 1)[1] if " " in line else line
        tg = trust_gate(root)
        if tg:  # allow rules are ignored until trusted: the real reason, not the tick's "permission denied: cd"
            w = r = tg
        r = r or w
        if not r:
            return _paint("g", f"● idle · 0 open · {u}{x}") + hint()
        f = "" if not (blocked and blocked[0].get("why")) else "/approve" if r.startswith("gated") else "" if r.startswith("waits on") else "/unblock"
        return _paint("g", f"● idle · nothing runnable: {r}{' → ' + f if f else ''}{' · last tick: ' + w if w else ''}") + hint()
    return _paint("r", "■ no loop: run autopilot")


# -- board -------------------------------------------------------------------------------------

def board(root: Path, st: dict) -> str:
    """state dict -> .autopilot/board.html (self-contained Artifact board); returns the relative path."""
    # shortcut: db API (`db.edits.insert`) is UNVERIFIED (artifact-capabilities skill was unavailable); fix dbAdd() in board.html only, when the skill is available.
    a = root / ".autopilot"
    a.mkdir(exist_ok=True)
    ed = []
    try:
        for ln in (a / "commands" / "edits-result.jsonl").read_text().splitlines()[-5:]:
            with contextlib.suppress(ValueError):
                ed.append(json.loads(ln))
    except OSError:
        pass
    data = json.dumps({**st, "edits": ed}, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    head, tail = (Path(__file__).parent / "board.html").read_text().split("@@STATE@@\n", 1)
    (a / "board.html").write_text(head + data + "\n" + tail)
    return ".autopilot/board.html"


# -- ui ----------------------------------------------------------------------------------------

_ID_RE = re.compile(r"^#\d+( ?[a-z])?\Z")  # \Z not $: $ admits a trailing newline
_OPS = ("move", "skip", "retry", "note")


def validate_edit(d: dict) -> dict | None:
    """A sanitized edit dict or None. Only whitelisted keys pass through."""
    op = d.get("op")
    if op not in _OPS:
        return None
    out = {"op": op}
    if op == "note":
        t = d.get("text")
        if not isinstance(t, str) or not t.strip() or len(t) > 500:
            return None
        out["text"] = t
        return out
    for k in ("id", "before") if op == "move" else ("id",):
        v = d.get(k)
        if k == "before" and v in (None, ""):
            out[k] = None  # move to end
            continue
        if not isinstance(v, str) or not _ID_RE.match(v):
            return None
        out[k] = v
    b = d.get("base")
    if b is not None:
        if not isinstance(b, str) or not re.match(r"[0-9a-f]{1,64}\Z", b):
            return None
        out["base"] = b
    return out


def make_handler(state_fn, cwd, key: str):
    """state_fn() -> state.json bytes (cached 1s here)."""
    cache = {"t": 0.0, "body": b"{}"}

    def state() -> bytes:
        if time.time() - cache["t"] > 1:
            try:
                cache["body"] = state_fn() or b"{}"
            except Exception:
                cache["body"] = b"{}"
            cache["t"] = time.time()
        return cache["body"]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def authed(self, u):
            """-> (ok, query_key_matched). Single auth check for every path."""
            q = parse_qs(u.query).get("key", [""])[0]
            ck = ""
            for part in self.headers.get("Cookie", "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "key":
                    ck = v
            ok_q = secrets.compare_digest(q.encode(), key.encode())
            return ok_q or secrets.compare_digest(ck.encode(), key.encode()), ok_q

        def do_POST(self):
            u = urlparse(self.path)
            ok, _ = self.authed(u)
            if not ok:
                return self.send(403, b"forbidden", "text/plain")
            if u.path not in ("/edit", "/wake"):
                return self.send(404, b"not found", "text/plain")
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return self.send(400, b"content-type must be application/json", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 <= n <= 8192:
                    raise ValueError
                d = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(d, dict):
                    raise TypeError
            except (ValueError, TypeError):
                return self.send(400, b"bad json", "text/plain")
            ap = Path(cwd) / ".autopilot"
            if u.path == "/wake":
                ap.mkdir(parents=True, exist_ok=True)
                (ap / "WAKE").open("a").close()
                os.utime(ap / "WAKE")
                return self.send(200, b'{"ok":true}', "application/json")
            e = validate_edit(d)
            if e is None:
                return self.send(400, b"bad edit", "text/plain")
            (ap / "commands").mkdir(parents=True, exist_ok=True)
            e["ts"] = int(time.time())
            with (ap / "commands" / "edits.jsonl").open("a") as f:
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
            self.send(200, b'{"ok":true}', "application/json")

        def do_GET(self):
            u = urlparse(self.path)
            ok, ok_q = self.authed(u)
            if not ok:
                return self.send(403, b"forbidden", "text/plain")
            extra = {"Set-Cookie": f"key={key}; Path=/; HttpOnly; SameSite=Lax"} if ok_q else None
            if u.path == "/state.json":
                self.send(200, state(), "application/json", extra)
            elif u.path == "/edits":
                rows = []
                try:
                    with (Path(cwd) / ".autopilot" / "edits-result.jsonl").open() as f:
                        for ln in f.read().splitlines()[-5:]:
                            with contextlib.suppress(ValueError):
                                rows.append(json.loads(ln))
                except OSError:
                    pass
                self.send(200, json.dumps(rows).encode(), "application/json", extra)
            elif u.path == "/":
                self.send(200, (Path(__file__).parent / "ui.html").read_bytes(), "text/html; charset=utf-8", extra)
            else:
                self.send(404, b"not found", "text/plain")

    return H


def ui(root: Path, port: int = 8787) -> int:
    """Serve the live pipeline view; prints the URL with the key. Blocks until interrupted."""
    # shortcut: stdlib http.server, poll not SSE; upgrade if >1 viewer or <2s latency needed
    root = Path(root).resolve()
    cmd = os.environ.get("STATE_CMD")

    def state_fn() -> bytes:
        if cmd:
            return subprocess.run(cmd, shell=True, cwd=root, capture_output=True, timeout=10).stdout
        return json.dumps(build_state(root, _today(), int(time.time())), separators=(",", ":"), ensure_ascii=False).encode()

    key = secrets.token_urlsafe(16)
    while True:
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(state_fn, root, key))
            break
        except OSError:
            port += 1
    print(f"http://{socket.gethostname()}:{port}/?key={key}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        srv.serve_forever()
    return 0


if __name__ == "__main__":  # hub.py launches the web view as `python -m vipr.pilot.view`
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--dir", default=".")
    a = ap.parse_args()
    raise SystemExit(ui(Path(a.dir), a.port))
