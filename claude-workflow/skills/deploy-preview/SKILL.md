---
name: deploy-preview
description: Deploy the current branch to the preview environment and smoke it. Use for "/deploy-preview", "deploy to preview". User-invoked only.
model: haiku
disable-model-invocation: true
---

# Deploy preview (explicit user command)

Modes: no arg → **queue for autopilot** (no confirm needed). `now` → run here (needs a clean tree). `exec` → autopilot tick only, for `.autopilot/commands/deploy-preview.md`.

1. No arg: write `.autopilot/commands/deploy-preview.md` (`kind: deploy-preview`, `approved: <date>`, `head: <hash>`), `touch .autopilot/WAKE`, output `queued: preview deploy (runs next tick)`. Stop.
2. `now`: `git status --porcelain | grep -v '^?? .autopilot/'` non-empty → "tree dirty (tick running?); queue it instead", stop. Deploys committed HEAD only.
3. Command: `.autopilot/config.json` `commands.preview`, else `npm run deploy-preview` if package.json has it; neither → "no preview deploy command; set commands.preview in .autopilot/config.json", stop (exec: delete packet, report).
4. Run it, `2>&1 | tail -20`; URL = last `https://` token. Failure → show the tail, stop.
5. Smoke when Playwright MCP is available: load the URL at 375px, no console errors; else `curl -sI` 2xx.
6. `exec`: delete the packet; append `<HH:MM> release: preview <url> smoke ok|FAILED <why>` to `.autopilot/events.log` and `.autopilot/log.md`. Output `preview: <url>  smoke ok|FAILED <why>`.
