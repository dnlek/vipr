# claude-workflow
Personal Claude Code workflow: `/todo` → `/next` / `/next-batch` → `/deliver`, plus `/autopilot` (autonomous loop), `/approve`, `/audit`, `/unblock`.

Install: `./install.sh` (symlinks into `~/.claude`, `autopilot` into `~/.local/bin`). Edit files here; changes are live.

- `skills/` — todo, next, next-batch, ship, commit, skip, what-next, tasks, tick, unblock, audit, debt, approve, design, merge, deploy-preview, deploy-prod (user-invoked only; queue the act for the next autopilot tick via `.autopilot/commands/`, `now` runs inline; commands from `.autopilot/config.json` `commands.{preview,prod,rollback}` or npm `deploy-preview`/`deploy`/`rollback`), autopilot (+ `autopilot.sh`, `progress.jq`)
- `agents/` — code-writer, auditor, todo-manager, scout, reviewer, indexer, learner

Autopilot: `autopilot [dir]` starts the hub (default); `autopilot loop` = plain tick loop. Works on the checked-out branch, main included; `--branch daily` opts into `autopilot/<date>`. Env: `BRANCH=current|daily`, `ON_IDLE=quit|repl|wait`, `FIVE_CAP`, `WEEK_CAP`, `MODEL`, `ONCE=1`. Per-project state in `<project>/.autopilot/` (config.json, sensors.md). `autopilot hub` = always-on session (`--rc[=NAME]` adds remote control, `--continue` resumes the last session here) (ticks run in background, events stream into it via Monitor, type there to /todo, /design, /approve; log: `.autopilot/live.log`). Hub env: `HUB_MODEL=sonnet`, `HUB_COMPACT_PCT=30` (autocompact at 30% of window via `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`). `autopilot chat` opens a phone-reachable session any time (`/todo`, `/design`). Idle with gates → `/design` (design packets) or `/approve`; both close themselves when done. Stop: `touch .autopilot/STOP`.

The hub launches with a one-line statusline (`hubline.sh`: working / idle / stopped, open steps).
Each tick `ready.sh` (no LLM) emits `ready to test` / `ready to ship` events into the hub: it says what to test and how, then waits for you to type merge / deploy preview / deploy prod (never run for you).

Pipeline view: `autopilot tasks [--watch]` (slots, queue, blocked), `autopilot state` (raw JSON), `autopilot ui [--port N]` (live web view; `hub` starts it and announces the URL).
