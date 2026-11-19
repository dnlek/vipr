---
name: tasks
description: List what autopilot has running, queued next, and blocked. Use for "/tasks", "what is autopilot doing", "what's blocked". Read only.
model: haiku
---

Run `autopilot tasks` (fallback: `bash <repo>/claude-workflow/skills/autopilot/autopilot.sh tasks`) from the project root. Print its output verbatim. No edits, no agents.

Output is the pipeline view (slots, queue, blocked, gates). Live version: `autopilot tasks --watch` (redraws every 2s, Ctrl-C to stop). Inside a Claude session use `!autopilot tasks` to show it inline.
