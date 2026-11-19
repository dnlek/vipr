---
name: tick
description: Start the next autopilot tick now, force a scout sensor, or run one tick past the usage cap. Use for "/tick", "/tick scout [code|page|analytics|deps]", "/tick force", "run autopilot now". User-invoked only.
model: haiku
disable-model-invocation: true
---

Queue only; the autopilot loop runs the tick (never run a tick here).

- `/tick` → `touch .autopilot/WAKE`.
- `/tick scout [name]` → for each sensor `name` (default: all of `code page analytics deps`), set `state.json` `.last.<name>` to `""` (`jq`, write via temp file) so its cooldown counts as expired, then `touch .autopilot/WAKE`.
- `/tick force` → `touch .autopilot/FORCE .autopilot/WAKE`. The loop consumes FORCE after one tick and skips the 5h usage-cap pause for that tick. Output exactly: `queued: next tick, past the usage cap (one tick)`, and skip the pgrep check below.

Then `pgrep -f '[a]utopilot'`: nothing → add "no loop running: start `autopilot`". Output one line: `queued: next tick` / `queued: scout <names> (runs only when no step is runnable)`.
