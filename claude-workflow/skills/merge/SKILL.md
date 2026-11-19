---
name: merge
description: Merge the current autopilot branch into main (fast-forward push, no checkout). Use for "/merge", "merge to main". User-invoked only.
model: haiku
disable-model-invocation: true
---

# Merge to main (explicit user command; never chain it from another skill)

Modes: no arg → confirm, then **queue for autopilot** (runs on the next tick, in background). `now` → confirm, run here (needs a clean tree). `exec` → autopilot tick only: run `.autopilot/commands/merge.md` already approved, no confirm.
Never switch branches.

1. `git fetch origin main`. Hash `H` = `git rev-parse HEAD` (exec: `head:` from the packet). `git log --oneline origin/main..H` = what ships; none → "nothing to merge" (exec: delete packet), stop. `git merge-base --is-ancestor origin/main H` false → "main is ahead; needs rebase/merge", stop.
2. `now` only: `git status --porcelain | grep -v '^?? .autopilot/'` non-empty → "tree dirty (tick running?); queue it instead", stop.
3. Not `exec`: `AskUserQuestion` "Merge N commits to main?" (≤8 subjects) → `Merge (Recommended)` / `Cancel`.
4. No arg: write `.autopilot/commands/merge.md` (`kind: merge`, `approved: <date>`, `head: H`), `touch .autopilot/WAKE`, output `queued: merge N commits (runs next tick)`. Stop.
5. `now`/`exec`: run the project's tests (`npx vitest run`, `pytest -q`, or the `test` script); failing → stop, list names (exec: delete packet, report as failed). Then `git push origin H:main`. Rejected (protected) → `gh pr create --fill --base main --head <branch>`, report the URL; no force.
6. `exec`: delete the packet and append `<HH:MM> release: merged N commits → main @ <hash>` (or the failure/PR URL) to `.autopilot/events.log` and `.autopilot/log.md`. Output `merged <n> commits → main @ <hash>`.
