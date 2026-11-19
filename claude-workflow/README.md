# claude-workflow
Personal Claude Code workflow: `/todo` → `/next` / `/next-batch` → `/ship`, plus `/autopilot` (autonomous loop), `/approve`, `/audit`, `/unblock`.

Install: `./install.sh` (symlinks into `~/.claude`, `autopilot` into `~/.local/bin`). Edit files here; changes are live.

- `skills/` — todo, next, next-batch, ship, commit, skip, what-next, unblock, audit, debt, approve, autopilot (+ `autopilot.sh`, `progress.jq`)
- `agents/` — code-writer, auditor, todo-manager, scout, reviewer, indexer, learner

Autopilot: `autopilot [dir]`. Env: `BRANCH=current`, `ON_IDLE=quit|repl|wait`, `FIVE_CAP`, `WEEK_CAP`, `MODEL`, `ONCE=1`. Per-project state in `<project>/.autopilot/` (config.json, sensors.md). Stop: `touch .autopilot/STOP`.
