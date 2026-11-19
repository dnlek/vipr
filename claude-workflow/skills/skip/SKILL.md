---
name: skip
description: Skip todo step. Mark it, no do. Use for "/skip", "/skip #141 r", "skip this step".
model: haiku
---

No code, no agents. One edit in todo.md only.

1. Step = argument (`#<id> <letter>`), else the step `/what-next` would pick (first `[ ]` step of first open item in `## Plan`). Find with `grep -n`, narrow Read.
2. Edit its box `[ ]` or `[~]` → `[-]` and append ` (skipped <today>)` to the bold name line. Reason in argument → add `: <reason>`.
3. Output 2 lines, terse:
   `skip: #<id> <letter> <name>`
   `next: #<id> <letter> <name>`
