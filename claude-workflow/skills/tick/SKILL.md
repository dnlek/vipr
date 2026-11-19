---
name: tick
description: Start the next autopilot tick now, or force a scout sensor. Use for "/tick", "/tick scout [code|page|analytics|deps]", "run autopilot now". User-invoked only.
model: haiku
disable-model-invocation: true
---

Queue only; the autopilot loop runs the tick (never run a tick here).

- `/tick` → `touch .autopilot/WAKE`.
- `/tick scout [name]` → for each sensor `name` (default: all of `code page analytics deps`), set `state.json` `.last.<name>` to `""` (`jq`, write via temp file) so its cooldown counts as expired, then `touch .autopilot/WAKE`.

Then `pgrep -f '[a]utopilot'`: nothing → add "no loop running: start `autopilot`". Output one line: `queued: next tick` / `queued: scout <names> (runs only when no step is runnable)`.
