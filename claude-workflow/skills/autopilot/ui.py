#!/usr/bin/env python3
"""Autopilot web view. GET / -> ui.html, GET /state.json -> state command stdout (cached 1s).
shortcut: python3 stdlib server, poll not SSE; upgrade if >1 viewer or <2s latency needed
"""
import argparse, os, secrets, socket, subprocess, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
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

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query).get("key", [""])[0]
            ck = ""
            for part in self.headers.get("Cookie", "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "key":
                    ck = v
            ok_q = secrets.compare_digest(q, KEY)
            if not (ok_q or secrets.compare_digest(ck, KEY)):
                return self.send(403, b"forbidden", "text/plain")
            extra = {"Set-Cookie": f"key={KEY}; Path=/; HttpOnly; SameSite=Lax"} if ok_q else None
            if u.path == "/state.json":
                self.send(200, state(cmd, cwd), "application/json", extra)
            elif u.path == "/":
                with open(os.path.join(HERE, "ui.html"), "rb") as f:
                    self.send(200, f.read(), "text/html; charset=utf-8", extra)
            else:
                self.send(404, b"not found", "text/plain")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--dir", default=os.getcwd())
    a = ap.parse_args()
    cmd = os.environ.get("STATE_CMD") or f"bash '{os.path.join(HERE, 'state.sh')}'"
    port = a.port
    while True:
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(cmd, a.dir))
            break
        except OSError:
            port += 1
    print(f"http://{socket.gethostname()}:{port}/?key={KEY}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
