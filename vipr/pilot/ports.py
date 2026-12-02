"""Ports of the autopilot driver: Harness (runs one tick of the model) and Sink (event output)."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class TickResult:
    out: str  # joined `result` text of the stream (autopilot.sh `out`)
    rc: int  # exit code of the harness process
    cost: float | None  # total_cost_usd from the result event, if any
    raw: Path  # the raw stream (.autopilot/last-tick.jsonl)


class Harness(Protocol):
    def run(
        self,
        prompt: str,
        *,
        budget: float,
        on_event: Callable[[str], None],
        extra_tools: Sequence[str] = (),
    ) -> TickResult: ...


class Sink(Protocol):
    def event(self, line: str) -> None: ...


class EventsLog:
    """Port of `ev()` (autopilot.sh:71): `HH:MM <line>` appended to .autopilot/events.log."""

    def __init__(self, root: Path | str = ".", enabled: bool = True) -> None:
        # enabled mirrors bash `[ -n "${HUB:-}" ]`: ev() is a no-op without a hub
        self.path = Path(root) / ".autopilot" / "events.log"
        self.enabled = enabled

    def event(self, line: str) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M')} {line}\n")
