---
name: deliver
description: Commit the finished todo steps, push, and deploy if asked. Use for "/deliver", "/deliver deploy", "commit and push", "commit, push and deploy".
model: haiku
---

# Ship (mechanical: the CHANGELOG already says what changed)

1. **Check.** Use the repo's own stack; never mention a stack that is absent. `pyproject.toml` → `uv run pytest -q` (tail 2) and `uv run ruff check`. `package.json` → `npx vitest run` piped through `grep -E "Tests |Test Files|FAIL"`, and the typecheck of each package touched. Both → run both. If anything fails, stop and report the failing names. Don't fix.
2. **Group.** `git status --short` and `git diff --stat`. One commit per todo item (`#id`), from the CHANGELOG entries added since the last commit. Files that two items share go in the later commit. Leave files that belong to no finished step unstaged, and say so.
3. **Message** per commit, from the item's CHANGELOG entry:
   `<type>(<scope>): <summary> (#<id> <letters>)`, then 1–3 `- ` lines, then the attribution lines from the session's system reminder.
   type: feat, fix, refactor, perf, test, chore, or docs. Scope: the area name used in recent `git log --oneline -10`.
4. **Push.** First run `bash ~/.claude/skills/pilot/sensors/code.sh`; if the JSON array is non-empty, stop, show the findings, and don't push. Then `git push`. If it's rejected, run `git pull --rebase` once and push again; if that conflicts, stop and report.
5. **Deploy** only when the argument says `deploy`. Target: only the package containing the session's working directory, even if other packages were committed; deploy others only when the argument names them (`deploy scool`), and then only those. At a monorepo root with no name given, ask which. List committed packages that were not deployed. If the target's `package.json` has a `deploy` script (none → say `no deploy target`): run `npm run deploy` there, piped through `grep -E "\[(OK|ERR|WARN)\]"`. If the CHANGELOG entry mentions the consumer, also run `npm run deploy:consumer`.
6. **Output:** one line per commit (`hash subject`), `pushed`, and `deployed: <targets>` or `not deployed`.
