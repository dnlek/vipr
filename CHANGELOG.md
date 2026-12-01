# Changelog

## 2026-11-30

- #21 a: `claude-workflow/skills/autopilot/sense.sh <name>` runs a sensor (`.autopilot/sensors/<name>.sh|.md` override, else shared `sensors/`): static JSON → `.autopilot/sense/<name>.json` minus Seen fps, prints `static <n>`; with an `.md` → `.out` + `llm`; sets `state.last.<name>`. `stack.sh` prints `node`/`uv`/`shell`. Test: `test/sense.test.sh`.
- #21 b: scout.md keeps only role/format/filters and loads `sensors/<name>.md`; page/analytics moved to `sensors/*.md`; SKILL.md config defaults list 10 sensors + `models`, step 4 runs `sense.sh` first, new arg `sense <name>`.
- #21 c: `due.sh` prints due sensors (cooldowns, yield multiplier, URL gating for page/live, only sensors that have a file). Test: `test/due.test.sh`.
- #21 d: `autopilot.sh` sense lane: before each work tick, first due sensor when a slot is free and usage is under cap; `static 0` costs no LLM; else `claude -p "/autopilot sense <name>"` capped by `SENSE_BUDGET` (0.5). Test: `test/wire.test.sh`.

## 2026-11-19

- #14 b: `reorder.sh` note op passes the note line to awk via `ENVIRON["NOTE_LINE"]` instead of `awk -v`, so `\n`/`\t`/`\\` in note text stay literal in `## Inbox`. Test: `test/reorder.test.sh` (`note keeps backslashes literally`).
- #14 c: `reorder.sh` move op: collapsed the identical `mode=item`/else arms into one `ids=$id; bf=$before`. No behavior change. Test: `test/reorder.test.sh` (9 ok, 0 fail).
- #18 a: `loop()` in `autopilot.sh` calls `reload_check` at the top of each iteration (never mid-tick): when the script's mtime changed and `bash -n` passes it logs `reload: autopilot.sh changed` and `exec`s itself with the original args (`ORIG_ARGS`, `AP_RELOAD=1`); on a syntax error it keeps the old code and logs `reload skipped: syntax error` once per edit. Hub now `export`s `HUB`/`ON_IDLE`; a reloaded hub loop (`AP_RELOAD` set) runs only `loop`, no second hub. Test: `test/reload.test.sh`.
- #11 h: `claude-workflow/skills/autopilot/render.sh` renders `state.sh` JSON to a self-contained `.autopilot/board.html` (same four columns and CSS as `ui.html`, state embedded as `<script type="application/json">`, edits written to the Artifact `edits` db collection instead of POST). Test: `test/render.test.sh`.
- #17 a: `why_idle` in `autopilot.sh` ignores `denied: <word>` matches unless the word is a known command (or `command -v` finds it), and never raises a permission packet for a step already `[x]`. Test: `test/whyidle.test.sh` (3 new cases).
- #11 i: tick reads pending `edits` from the Artifact db (step 1a), publishes `board.html` after `render.sh` (step 8a, skipped when `board_hash` unchanged), tick `--allowedTools` adds `Artifact ArtifactData`. Also fixed missing space before `--model` in the tick `claude -p` line. Manual Artifact check not run (tools unavailable headless). Test: `bash -n autopilot.sh`.
