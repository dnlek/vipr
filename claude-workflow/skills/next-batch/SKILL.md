---
name: next-batch
description: Run several independent open todo.md steps at once with parallel code-writer agents. Use for "/next-batch", "/next-batch 3", "/next-batch #141", "run these in parallel", "do several steps at once".
---

# Parallel subtasks (Opus orchestrates, executors implement)

Same rules as `/next` (read `~/.claude/skills/next/SKILL.md` steps 2–4 for routing, brief and verify), with these changes:

1. **Pick**: if the prompt gives `picked: <ids>` (autopilot tick), run exactly those; else run `vipr pilot sched` (one id per line; honors free slots, usage cap, Files clashes) and use its output. If neither is available, pick up to N steps (argument; default 3, max 4) from `## Plan`, or all open steps of `#<id>`. A step qualifies only if:
   - its needs are all `[x]`, and it doesn't need another picked step;
   - its `Files:` share no file with another picked step (same package is fine; same file is not);
   - it isn't `inline`, DB migration, or `[AUDIT]`; those run alone via `/next`.
   Claim each picked step before briefing it: run `vipr pilot claim <id>`. If it prints `taken`, drop it and pick the next open step that qualifies. Release every claimed step on finish or failure with `vipr pilot release <id>`.
   Fewer than 2 qualify → say why (clash, approval, oversize) and, if `/unblock` could fix it, suggest it; otherwise run `/next` instead.
2. **Brief** each as in `/next`, but replace the "When done" line with:
   `Do not edit todo.md or CHANGELOG.md. Do not commit. Other agents are editing other files in this tree at the same time: touch only your step's files, and if a test fails in a file you didn't touch, report it, don't fix it.`
   Send all Agent calls in one message.
   agy steps start as background Bash calls in that same message.
3. **Collect.** As each report arrives, note it; don't verify until all are back.
4. **Verify once**: run every touched package's tests + typecheck (one command each, filtered as in `/next`), then `git diff --stat`. Each agent's files must match its step. A failure goes to the agent that owns the failing file via SendMessage (2-round cap, as in `/next`).
5. **Record** (you, sequentially): mark each passing step `[x]` in todo.md with its size, date and `Left:` line; add the CHANGELOG entries; failed or review-failed steps get `[~]` + `Blocked:`, and in an autopilot tick are re-planned via `/todo` (split or retry note) without stopping the other steps.
6. **Output** (one line per step): `✓|✗ #<id> <letter> <name> — <tests>`, then `→ next: …`.
