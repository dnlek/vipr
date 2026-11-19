---
name: deploy-prod
description: Deploy to production (code must already be on main), smoke it, roll back on failure. Use for "/deploy-prod", "deploy to prod". User-invoked only.
model: haiku
disable-model-invocation: true
---

# Deploy prod (explicit user command; never chain it from another skill)

Modes: no arg → confirm, then **queue for autopilot**. `now` → confirm, run here (needs a clean tree). `exec` → autopilot tick only, for `.autopilot/commands/deploy-prod.md`, no confirm.

1. `git fetch origin main`. `H` = `git rev-parse HEAD`. `git merge-base --is-ancestor H origin/main` false → "HEAD isn't on main; run /merge first", stop. `exec`: `H` ≠ the packet's `head:` → "head moved since approval; re-issue /deploy-prod", delete packet, stop. Deploys exactly this committed code.
2. `now`: `git status --porcelain | grep -v '^?? .autopilot/'` non-empty → "tree dirty (tick running?); queue it instead", stop.
3. Not `exec`: `AskUserQuestion` "Deploy <hash> <subject> to PROD?" (`git log --oneline -5` in the description) → `Deploy (Recommended)` / `Cancel`.
4. No arg: write `.autopilot/commands/deploy-prod.md` (`kind: deploy-prod`, `approved: <date>`, `head: H`), `touch .autopilot/WAKE`, output `queued: prod deploy of <hash> (runs next tick)`. Stop.
5. `now`/`exec`: command = `.autopilot/config.json` `commands.prod`, else `npm run deploy`; neither → say so, stop. Run the tests first (as `/merge` step 5); failing → stop. Deploy, `2>&1 | tail -20`. Smoke the prod URL (Playwright load, else `curl -sI` 2xx). Failure → `commands.rollback` / `npm run rollback` if present, else report and leave a revert for the user (a headless tick never pushes the revert).
6. `exec`: delete the packet; append `<HH:MM> release: prod <hash> smoke ok|FAILED <rolled back?>` to `.autopilot/events.log` and `.autopilot/log.md`; `PushNotification` on failure. Output `prod: <url>  smoke ok|FAILED`.
