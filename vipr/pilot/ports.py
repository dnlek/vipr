# ruff: noqa: E501
"""Ports of the autopilot driver: Harness (runs one tick of the model) and Sink (event output)."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class TickResult:
    out: str  # joined `result` text of the stream (the former bash `out`)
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


class Frontend(Protocol):
    """Where the loop's exceptions go and who answers gate packets (Claude hub today; terminal/unattended later)."""

    def notify(self, line: str) -> None: ...

    def ask(self, packet: Path) -> None: ...


class ClaudeHubFrontend:
    """Claude hub: events land in events.log (the hub's Monitor); a gate packet becomes a `gates waiting` event."""

    def __init__(self, root: Path | str = ".") -> None:
        self.log = EventsLog(root)

    def notify(self, line: str) -> None:
        self.log.event(line)

    def ask(self, packet: Path) -> None:
        kind = next((ln for ln in packet.read_text(encoding="utf-8").splitlines() if ln.startswith("kind:")), "kind:")
        self.notify(f"gates waiting (1): {packet.name}:{kind} -> /approve now for non-design, ask /design (Design now / Later) for kind design")


class EventsLog:
    """Port of `ev()` (former bash driver): `HH:MM <line>` appended to .autopilot/events.log."""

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
