"""Notifier: stderr line and/or shell command per event. Events carry counts and ids, never text."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path

from orchestrator import config
from orchestrator.harness import store

log = logging.getLogger(__name__)
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _cfg() -> dict:
    raw = config.load_config_file([Path.cwd()]).get("harness", {}).get("notify", {})
    return raw if isinstance(raw, dict) else {}


def _seconds(v: object) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*", str(v))
    return float(m[1]) * _UNITS[m[2] or "s"] if m else 3600.0


def _line(ev: dict) -> str:
    e = ev["event"]
    if e == "pending":
        by = ", ".join(f"{t} {n}" for t, n in ev["by_type"].items())
        return f"vipr learn: {ev['n']} pending ({by}) → {ev['review']}"
    lift = ev.get("lift")
    tail = f" ({ev['reason']})" if e == "retired" else ""
    return f"vipr learn: {e} {ev['kind']} {ev['type']} {ev['id']} lift {lift}{tail}"


def _due(event: str, every: float, db: str | None) -> bool:
    conn = store._connect(store.resolve_path(db))
    now = time.time()
    with conn:
        row = conn.execute("SELECT ts FROM notices WHERE event=?", (event,)).fetchone()
        if row and now - row[0] < every:
            return False
        conn.execute("INSERT OR REPLACE INTO notices(event, ts) VALUES(?,?)", (event, now))
    return True


def _block(s: str) -> str:
    return "\n".join("  " + ln for ln in s.splitlines())


def _gates_dir(cfg: dict) -> Path | None:
    if cfg.get("gates"):
        return Path(str(cfg["gates"])).expanduser()
    d = Path.cwd() / ".autopilot" / "gates"
    return d if d.is_dir() else None


def _packet(r: tuple, probs: list[str]) -> str:
    id_, kind, type_, scope, text, source, in_n, in_w, out_n, out_w = r
    lines = text.splitlines()
    body = lines[:20] + (["..."] if len(lines) > 20 else [])
    where = f"{scope}" if scope else ""
    ask = f"Learned {type_} for `{kind}`{', scope ' + where if where else ''}: approve it?"
    prov = f"{source}" if source else ""
    if probs:
        prov += ("; " if prov else "") + "lessons from problems: " + "; ".join(probs[:5])
    return (
        f"---\nkind: learning\nstep: learn-{id_}\nask: {ask}\n"
        f"text: |\n{_block(chr(10).join(body))}\n"
        f"provenance: {json.dumps(prov or 'unknown')}\n"
        f"trial: in {in_w}/{in_n}, out {out_w}/{out_n}\n"
        f"commands:\n  - vipr learn approve {id_}\n  - vipr learn reject {id_}\n"
        f'  - vipr learn edit {id_} --text "..."\n---\n'
    )


def _sync_gates(d: Path, db: str | None) -> None:
    """One learn-<id>.md per candidate item; packets of items no longer candidate are removed."""
    conn = store._connect(store.resolve_path(db))
    rows = conn.execute(
        "SELECT id, kind, type, scope, text, source, in_n, in_wins, out_n, out_wins"
        " FROM knowledge WHERE status='candidate' ORDER BY created, rowid"
    ).fetchall()
    d.mkdir(parents=True, exist_ok=True)
    keep = set()
    for r in rows:
        probs: list[str] = []
        if r[2] == "rule":
            for (p,) in conn.execute(
                "SELECT problems FROM lessons WHERE kind=? ORDER BY ts DESC LIMIT 5", (r[1],)
            ):
                probs += json.loads(p or "[]")
        name = f"learn-{r[0]}.md"
        keep.add(name)
        (d / name).write_text(_packet(r, probs))
    for f in d.glob("learn-*.md"):
        if f.name not in keep:
            f.unlink()


def send(event: dict, db: str | None = None) -> None:
    """Deliver `event` ({"event": "pending"|"promoted"|"retired", ...}); never raises."""
    try:
        cfg = _cfg()
        every = _seconds(cfg.get("every", "1h"))
        kinds = cfg.get("kind", "stderr")
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        if "gate" in kinds and (d := _gates_dir(cfg)):
            _sync_gates(d, db)  # not rate limited: packets must track the queue
        if event.get("event") == "pending" and not _due("pending", every, db):
            return
        for k in kinds:
            if k == "stderr":
                sys.stderr.write(_line(event) + "\n")
            elif k == "command" and cfg.get("command"):
                try:
                    subprocess.run(
                        str(cfg["command"]), shell=True, input=json.dumps(event),
                        text=True, timeout=10, check=True, capture_output=True,
                    )  # fmt: skip
                except (subprocess.SubprocessError, OSError) as e:
                    sys.stderr.write(f"vipr learn: notify command failed: {e}\n")
    except Exception as e:
        log.warning("notify failed: %s", e)
