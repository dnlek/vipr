---
name: what-next
description: Say next todo step. No do. Use for "/what-next", "what is next", "what's next".
model: haiku
---

Read only. No code, no agents, no edits.

1. `grep -nE "^\s*([0-9a-z]+\.|-) \[[ ~]\]" todo.md | head -5` — first open step of first open item in `## Plan` order (skip `[x]` done, `[-]` skipped).
2. Read only that step's lines (narrow Read). Its `needs` not `[x]` → take the next open step whose needs are done.
3. Output 2 lines, terse:
   `next: #<id> <letter> <name> (<size>, <model>)`
   `<what it do, ≤12 words>`
