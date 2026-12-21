---
name: next
description: Pick the next open subtask in todo.md and get it done, delegated to a Sonnet/Haiku executor or inline. Use for "/next", "/next inline", "/next #141 r".
---

# Next subtask (Opus orchestrates, executor implements)

The orchestrator does not read source code. It reads the step, writes the brief, and checks the result.

1. **Pick.** The argument names an item or step if given; otherwise take the first `[ ]` step (with its needs done) of the first open item in `## Plan`. Read only that item's lines (`grep -n` then a narrow Read).
   **Claim** before any work: run `vipr pilot claim <id>`. If it prints `taken`, pick the next open step instead and claim that. Release on finish or failure with `vipr pilot release <id>`.
2. **Route** (no `Agent` tool, e.g. running inside agy → do the step yourself whatever its tag, then Verify)
   - `inline` in the argument or the step → do it yourself here, then go to 4.
   - The step lacks paths or a test → fill them in todo.md first (as /todo would), then delegate.
   - `[DESIGN]` / visual work → `frontend-design` skill guidance in the brief; `[AUDIT]` → `/audit` flow (auditor agent).
   - Step model tag `agy` or `agy:<model>`, or `agy` in the argument → Bash with `run_in_background` (a run can take up to 30 min): `vipr pilot agy "<id>" [--model <model>]`, then Verify as usual. The agent doesn't touch todo.md/CHANGELOG.md, so you record the step yourself. Read the diff every time (no reviewer saw it). `ok: false` → report `error`/`denied`, then hand the same step, with the current diff, to a sonnet code-writer (no second agy round; its brief says the tree may already hold agy's partial edits).
   - Otherwise → `Agent(subagent_type: "code-writer", model: <the step's model: sonnet|haiku>)`.
3. **Brief** (copy the step; add nothing you'd have to look up):
   ```
   Repo: <abs path>. Task: todo.md #<id> <letter> — <name>.
   <step text verbatim: files, cause, reuse, test, done-when>
   Tests: <the step's test command> from the repo root; typecheck: <cmd>. Both must pass.
   When done: mark the step `[x]` in todo.md as "(<size>; done <date>, CHANGELOG)" with a `Left:` line if anything was skipped;
   add or extend today's CHANGELOG.md entry for #<id>, in the file's style. Do not commit. Don't touch other dirty files.
   Report ≤15 lines: files (1 line each), exact test command + counts, Left/untested.
   ```
4. **Verify** (cheaply): rerun the test command piped through `grep -E "Tests |Test Files|FAIL|passed|failed"`; check `git diff --stat`. Read the diff only for DB writes, auth, money, migrations, or a stat touching files outside the step. On failure, send the agent the failing output with SendMessage. Don't start a new agent or fix it yourself, unless the fix is under 5 lines. After 2 failed rounds, stop: mark the step `[~]` with a `Blocked:` line and report. Step has `needs user` → don't guess; say `→ /unblock`.
   Agent reports the brief's cause was wrong → fix the step text in todo.md, don't re-delegate blind.
5. **Output** (≤5 lines): `✓ #<id> <letter> <name>`, tests count, Left (if any), `→ next: <letter> <name>`.

Between steps the user may `/clear`: all state lives in todo.md and the working tree.
