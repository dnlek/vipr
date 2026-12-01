"""Run-level state, behind a small interface.

What the engine persists per run. Today that is one summary file under the reviews directory;
the per-cycle review artifacts still go through ``storage.save_cycle`` (not yet routed here).
The workspace file index (``.vipr/files.db``) is a rebuildable cache and is not run state, so it
stays in ``vipr_state``.

A server deployment would add a second implementation backed by a database. Nothing above this
module should assume files.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class RunStateStore(Protocol):
    def write_run_summary(self, results: list[dict]) -> None: ...


class FileRunStateStore:
    """Writes ``run_summary.json`` into a reviews directory."""

    def __init__(self, reviews_dir: Path) -> None:
        self.reviews_dir = Path(reviews_dir)

    def write_run_summary(self, results: list[dict]) -> None:
        self.reviews_dir.mkdir(parents=True, exist_ok=True)
        payload = {"timestamp": datetime.now(UTC).isoformat(), "tasks": results}
        (self.reviews_dir / "run_summary.json").write_text(json.dumps(payload, indent=2))
