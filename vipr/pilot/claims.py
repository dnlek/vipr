"""Task claims: one session owns one todo id at a time.

Public API dispatches to the backend named by `claims.backend` in `.autopilot/config.json`.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from pathlib import Path


class ClaimError(Exception):
    pass


def _alive(pid: int) -> bool:
    return pid > 0 and (Path("/proc") / str(pid)).exists()


class LocalBackend:
    """`.autopilot/claims/<id>.json`, created O_EXCL; stale when its recorded pid is gone."""

    def __init__(self, root: Path):
        self.dir = Path(root) / ".autopilot" / "claims"

    def _read(self, p: Path) -> dict | None:
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    def _stale(self, p: Path) -> bool:
        d = self._read(p)
        # shortcut: unreadable file (mid-write) counts as live, not stale;
        # upgrade if writers can crash between open and write
        return d is not None and not _alive(int(d.get("pid") or 0))

    def claim(self, id: str, session: str) -> bool:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / f"{id}.json"
        # owner = parent (the agent session that ran `vipr pilot claim`), not this process
        body = json.dumps({"session": session, "pid": os.getppid()})
        for _ in range(2):
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                if not self._stale(p):
                    return False
                # shortcut: two racing reclaimers can both unlink;
                # upgrade to a lock file if stale claims get contended
                p.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w") as f:
                f.write(body)
            return True
        return False

    def release(self, id: str) -> None:
        (self.dir / f"{id}.json").unlink(missing_ok=True)

    def active(self) -> dict:
        out = {}
        for p in sorted(self.dir.glob("*.json")):
            d = self._read(p)
            if d is not None and not self._stale(p):
                out[p.stem] = d
        return out


class GitBackend:
    """Claims committed to the repo; a rejected push means another machine won. No staleness."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / ".autopilot" / "claims"

    def _git(self, *args: str) -> bool:
        r = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True)
        return r.returncode == 0

    def _pull(self) -> bool:
        # explicit remote + branch: no upstream tracking needed (a plain clone or push may lack it)
        r = subprocess.run(["git", "-C", str(self.root), "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True)
        return r.returncode == 0 and self._git("pull", "--rebase", "origin", r.stdout.strip())

    def claim(self, id: str, session: str) -> bool:
        # shortcut: one pull + one push, no retry; upgrade if claim races get common
        self._pull()
        p = self.dir / f"{id}.json"
        if p.exists():
            return False
        self.dir.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"session": session, "host": socket.gethostname()}))
        rel = str(p.relative_to(self.root))
        if self._git("add", "--", rel) and self._git("commit", "-m", f"claim {id}", "--", rel):
            if self._pull() and self._git("push", "origin", "HEAD"):
                return True
            self._git("rebase", "--abort")
            self._git("reset", "--hard", "HEAD~1")
        p.unlink(missing_ok=True)
        return False

    def release(self, id: str) -> None:
        p = self.dir / f"{id}.json"
        if not p.exists():
            return
        rel = str(p.relative_to(self.root))
        if self._git("rm", "-q", "-f", "--", rel) and self._git(
            "commit", "-m", f"release {id}", "--", rel
        ):
            self._pull()
            self._git("push", "origin", "HEAD")

    def active(self) -> dict:
        out = {}
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(d, dict):
                out[p.stem] = d
        return out


class GithubBackend:
    """Issue assignee + `in-progress` label is the cross-machine lock; local files record ours.

    Issues are per item: step `#207 h` maps via `.autopilot/idmap.json` on `#207`.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / ".autopilot" / "claims"

    def _gh(self, *args: str) -> str:
        try:
            r = subprocess.run(["gh", *args], capture_output=True, text=True, cwd=self.root)
        except OSError as e:
            raise ClaimError(f"gh not runnable: {e}") from e
        if r.returncode != 0:
            raise ClaimError(f"gh {' '.join(args[:2])} failed: {r.stderr.strip()}")
        return r.stdout

    def _issue(self, id: str) -> str:
        item = id.split()[0]
        try:
            m = json.loads((self.root / ".autopilot" / "idmap.json").read_text())
            return str(m[item])
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ClaimError(f"{item} not in .autopilot/idmap.json (run issues migrate)") from e

    def claim(self, id: str, session: str) -> bool:
        n = self._issue(id)
        me = self._gh("api", "user", "--jq", ".login").strip()
        who = json.loads(self._gh("issue", "view", n, "--json", "assignees"))["assignees"]
        if any(a["login"] != me for a in who):
            return False
        self._gh("issue", "edit", n, "--add-assignee", "@me", "--add-label", "in-progress")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{id}.json").write_text(json.dumps({"session": session}))
        return True

    def release(self, id: str) -> None:
        self._gh(
            "issue", "edit", self._issue(id),
            "--remove-assignee", "@me", "--remove-label", "in-progress",
        )  # fmt: skip
        (self.dir / f"{id}.json").unlink(missing_ok=True)

    def active(self) -> dict:
        out = {}
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(d, dict):
                out[p.stem] = d
        return out


BACKENDS = {"local": LocalBackend, "git": GitBackend, "github": GithubBackend}


def backend(root: Path):
    try:
        cfg = json.loads((Path(root) / ".autopilot" / "config.json").read_text())
        name = (cfg.get("claims") or {}).get("backend", "local")
    except (OSError, ValueError, AttributeError):
        name = "local"
    if name not in BACKENDS:
        raise ClaimError(f"unknown claims.backend {name!r} (known: {', '.join(sorted(BACKENDS))})")
    return BACKENDS[name](root)


def claim(root: Path, id: str, session: str) -> bool:
    return backend(root).claim(id, session)


def release(root: Path, id: str) -> None:
    backend(root).release(id)


def active(root: Path) -> dict:
    return backend(root).active()
