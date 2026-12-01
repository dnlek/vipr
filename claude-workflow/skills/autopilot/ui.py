#!/usr/bin/env python3
"""Autopilot web view. GET / -> ui.html, GET /state.json -> state command stdout (cached 1s).
shortcut: python3 stdlib server, poll not SSE; upgrade if >1 viewer or <2s latency needed
"""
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

HERE = Path(__file__).absolute().parent
KEY = secrets.token_urlsafe(16)
cache = {"t": 0.0, "body": b"{}"}


def state(cmd, cwd):
    if time.time() - cache["t"] > 1:
        try:
            r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, timeout=10)
            cache["body"] = r.stdout or b"{}"
        except Exception:
            cache["body"] = b"{}"
        cache["t"] = time.time()
    return cache["body"]


ID_RE = re.compile(r"^#\d+( ?[a-z])?\Z")  # \Z not $: $ admits a trailing newline
OPS = ("move", "skip", "retry", "note")


def validate_edit(d):
    """Return a sanitized edit dict or None. Only whitelisted keys pass through."""
    op = d.get("op")
    if op not in OPS:
        return None
    out = {"op": op}
    if op == "note":
        t = d.get("text")
        if not isinstance(t, str) or not t.strip() or len(t) > 500:
            return None
        out["text"] = t
        return out
    keys = ("id", "before") if op == "move" else ("id",)
    for k in keys:
        v = d.get(k)
        if k == "before" and v in (None, ""):
            out[k] = None  # move to end
            continue
        if not isinstance(v, str) or not ID_RE.match(v):
            return None
        out[k] = v
    b = d.get("base")
    if b is not None:
        if not isinstance(b, str) or not re.match(r"[0-9a-f]{1,64}\Z", b):
            return None
        out["base"] = b
    return out


def make_handler(cmd, cwd):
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
            ok_q = secrets.compare_digest(q.encode(), KEY.encode())
            return ok_q or secrets.compare_digest(ck.encode(), KEY.encode()), ok_q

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
            extra = {"Set-Cookie": f"key={KEY}; Path=/; HttpOnly; SameSite=Lax"} if ok_q else None
            if u.path == "/state.json":
                self.send(200, state(cmd, cwd), "application/json", extra)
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
                with (HERE / "ui.html").open("rb") as f:
                    self.send(200, f.read(), "text/html; charset=utf-8", extra)
            else:
                self.send(404, b"not found", "text/plain")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--dir", default=str(Path.cwd()))
    a = ap.parse_args()
    cmd = os.environ.get("STATE_CMD") or f"bash '{HERE / 'state.sh'}'"
    port = a.port
    while True:
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(cmd, a.dir))
            break
        except OSError:
            port += 1
    print(f"http://{socket.gethostname()}:{port}/?key={KEY}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        srv.serve_forever()


if __name__ == "__main__":
    main()
