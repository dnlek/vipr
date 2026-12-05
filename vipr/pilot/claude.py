"""ClaudeHarness: port of the `claude -p ... | tee` chain of the former bash driver (tick)."""

from __future__ import annotations

import json
import math
import re
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from .ports import TickResult

# allow.base lives in the skill dir
SKILL_DIR = Path(__file__).resolve().parents[2] / "claude-workflow" / "skills" / "pilot"
# claude -p can stay alive after its final result (seen: idle with a playwright-mcp child),
# which blocked the loop and left the hub on "tick running". Seconds of silence before it is ended.
_LINGER = 30.0


def _jc(v: object) -> str:
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def _desc(t: dict) -> str:
    inp = t.get("input") if isinstance(t.get("input"), dict) else {}
    d = re.sub(r"\s+", " ", str(inp.get("description") or ""))[:80]
    return f"{inp.get('subagent_type') or 'agent'}: {d}"


def _blocks(e: dict, kind: str, name: str | None = None) -> list[dict]:
    c = (e.get("message") or {}).get("content") if isinstance(e.get("message"), dict) else None
    if not isinstance(c, list):
        return []
    return [
        b
        for b in c
        if isinstance(b, dict) and b.get("type") == kind and (name is None or b.get("name") == name)
    ]


class _Tracker:
    """former slots and agents jq filters in one pass: (slots line | None, agent event lines)."""

    def __init__(self) -> None:
        self.s: list[dict] = []
        self.m: dict[str, str] = {}

    def feed(self, e: dict) -> tuple[str | None, list[str]]:
        emit, out = False, []
        if e.get("type") == "assistant":
            for t in _blocks(e, "tool_use", "Agent"):
                d = _desc(t)
                self.s.append({"id": t.get("id"), "desc": d, "since": math.floor(time.time())})
                self.m[t.get("id")] = d
                out.append("▶ " + d)
                emit = True
        elif e.get("type") == "user":
            for r in _blocks(e, "tool_result"):
                i = r.get("tool_use_id")
                if any(x["id"] == i for x in self.s):
                    self.s = [x for x in self.s if x["id"] != i]
                    emit = True
                if i in self.m:  # the former agents filter tracked its own map; same keys here
                    out.append(("✗ " if r.get("is_error") else "✓ ") + self.m.pop(i))
        return (_jc(self.s) if emit else None), out


class ClaudeHarness:
    def __init__(
        self, model: str, root: Path | str = ".", skill_dir: Path | str = SKILL_DIR
    ) -> None:
        self.model, self.root, self.skill_dir = model, Path(root), Path(skill_dir)

    @property
    def _ap(self) -> Path:
        return self.root / ".autopilot"

    def tools(self, *extra: str) -> str:
        """allow.base + .autopilot/allow.txt + extras, blanks dropped, space-joined (:73)."""
        txt = (self.skill_dir / "allow.base").read_text()
        p = self._ap / "allow.txt"
        txt += (
            p.read_text() if p.exists() else ""
        )  # plain concat like cat: no trailing newline merges lines
        txt += "".join(x + "\n" for x in extra)
        return " ".join(ln for ln in txt.split("\n") if ln != "")

    def argv(self, prompt: str, budget: float, extra_tools: Sequence[str] = ()) -> list[str]:
        return [
            "claude", "-p", prompt, "--model", self.model, "--max-budget-usd", str(budget),
            "--permission-mode", "acceptEdits", "--allowedTools", self.tools(*extra_tools),
            "--output-format", "stream-json", "--verbose",
        ]  # fmt: skip

    def _pct(self, key: str) -> float:
        """former bash pct(): utilization % of a usage window, 0 once its resetsAt has passed."""
        try:
            w = (json.loads((self._ap / "usage.json").read_text()) or {}).get(key) or {}
            if (w.get("resetsAt") or 0) > time.time():
                return math.floor((w.get("utilization") or 0) * 1000) / 10
        except (OSError, ValueError, AttributeError):
            pass
        return 0

    def _write(self, name: str, text: str) -> None:
        tmp = self._ap / (name + ".tmp")
        tmp.write_text(text)
        tmp.replace(self._ap / name)

    def run(
        self,
        prompt: str,
        *,
        budget: float,
        on_event: Callable[[str], None],
        extra_tools: Sequence[str] = (),
    ) -> TickResult:
        self._ap.mkdir(parents=True, exist_ok=True)
        raw = self._ap / "last-tick.jsonl"
        b5, b7 = self._pct("five_hour"), self._pct("seven_day")
        tr, rl, saw_rl, results, cost = _Tracker(), None, False, [], None
        # stderr merged like `2>&1`; non-JSON lines are skipped (jq fromjson?)
        p = subprocess.Popen(
            self.argv(prompt, budget, extra_tools),
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        bg, timer, ended = False, None, []

        def end() -> None:
            ended.append(1)
            p.terminate()

        with raw.open("w", encoding="utf-8") as f:
            for line in p.stdout:  # type: ignore[union-attr]
                if timer:
                    timer.cancel()
                    timer = None
                f.write(line)
                f.flush()
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                slots, lines = tr.feed(e)
                if slots is not None:
                    self._write("slots.json", slots + "\n")
                for ln in lines:
                    on_event(ln)
                if e.get("subtype") == "background_tasks_changed":
                    bg = bool(e.get("tasks"))
                if e.get("type") == "result":
                    if e.get("result"):
                        results.append(str(e["result"]))
                    cost = e.get("total_cost_usd", cost)
                    if not bg:  # final answer given; a process that outlives it by _LINGER is ended
                        timer = threading.Timer(_LINGER, end)
                        timer.daemon = True
                        timer.start()
                elif e.get("type") == "rate_limit_event":
                    saw_rl = True
                    rl = (e.get("rate_limit_info") or {}).get("unifiedWindows")
        if timer:
            timer.cancel()
        rc = p.wait()
        rc = 0 if ended else rc  # ended by us after its result: not a failed tick
        # shortcut: non-JSON stream lines are skipped; bash's jq over the raw file aborts
        # there. upgrade if a claude build interleaves JSON-breaking output.
        out = "\n".join(results)
        # usage.json = last rate_limit_event's windows (missing -> "null"); none seen -> untouched
        if saw_rl:
            self._write("usage.json", _jc(rl) + "\n")
        u5, u7 = self._pct("five_hour"), self._pct("seven_day")
        d5 = u5 if u5 - b5 < 0 else u5 - b5  # window reset mid-tick -> whole new value
        d7 = u7 if u7 - b7 < 0 else u7 - b7
        what = out.rstrip("\n").split("\n")[-1]
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        led = {
            "ts": ts,
            "five_hour": u5,
            "seven_day": u7,
            "d5": float(f"{d5:.6g}"),
            "d7": float(f"{d7:.6g}"),
            "what": what,
        }
        with (self._ap / "cost.jsonl").open("a", encoding="utf-8") as f:
            f.write(_jc(led) + "\n")
        return TickResult(out=out, rc=rc, cost=cost, raw=raw)
