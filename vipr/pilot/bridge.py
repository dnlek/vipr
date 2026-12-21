"""Copy `.autopilot/outcomes.jsonl` lines into harness.db (calls + outcomes)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

from orchestrator.harness import store

log = logging.getLogger(__name__)
_OK = {"shipped", "approved"}


def sync(root: Path, db: str | None = None) -> int:
    """Record new complete outcome lines; return how many were recorded.

    The offset (bytes, `.autopilot/outcomes.offset`) covers only complete lines and
    stops before a line whose db write failed, so it is retried next time."""
    root = Path(root)
    src, off_file = root / ".autopilot" / "outcomes.jsonl", root / ".autopilot" / "outcomes.offset"
    try:
        start = int(off_file.read_text().strip())
    except (OSError, ValueError):
        start = 0
    try:
        with src.open("rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:
        return 0
    pos, done, skipped = start, 0, 0
    while (nl := data.find(b"\n", pos - start)) != -1:
        raw = data[pos - start : nl]
        try:
            o = json.loads(raw)
            kind, model = o["kind"], o["model"]
            if not kind or not model:
                raise KeyError
            ok = o.get("result") in _OK
            task = f"{root.name}:{o.get('id')}"
            attempt = int(o.get("rounds") or 0)
            job = SimpleNamespace(
                task_id=task, kind=kind, attempt=attempt, arm=None, learn=False, scope=root.name
            )
            call = {"model": model, "cost_usd": o.get("cost"), "outcome": o.get("result")}
        except (ValueError, TypeError, KeyError, AttributeError):
            skipped += 1
            pos = start + nl + 1
            continue
        if not (
            store.record_calls(db, job, f"pilot:{task}:{o.get('ts', pos)}", [call])
            and store.record_outcome(db, task, attempt, ok, [])
        ):
            break
        done += 1
        pos = start + nl + 1
    if skipped:
        log.info("pilot bridge skipped %d outcome lines without kind/model", skipped)
    if pos != start:
        off_file.write_text(str(pos))
    return done
