# Changelog

## 2026-11-30

- #21 m: `autopilot.sh` runs `tidy.sh` each pass (`tidy: <n> changes` event) and `gitscan.sh` once per pass (event only when the line changes); hub shows `dirty:` and offers `/deliver`. Test: `test/wire.test.sh`.
- #21 n: `.github/workflows/test.yml` (from `ci-init.sh`): uv job (`uv sync`, `pytest -q`) and shell job (`test/*.test.sh`) on push and pull_request.
- #23 c: `/approve` on `kind: permission`: Allow for autopilot appends `rules:` to `.autopilot/allow.txt`, queues a `retry` op when `retry: yes`, deletes the packet, touches WAKE; Allow always also prints the `permissions.allow` lines to paste.
- #21 k: `ci-init.sh` writes `.github/workflows/test.yml` per stack (node/uv/shell; refuses if present unless `--force`, refuses with no stack); `/deliver` runs `sensors/code.sh` before push and stops on findings. Test: `test/ci-init.test.sh`.
- #21 l: `gitscan.sh` prints one `dirty: … → /deliver` line when dirty files, oldest change age or unpushed commits pass `MAX_DIRTY`/`MAX_DIRTY_AGE_H`/`MAX_UNPUSHED`, naming the done items those files belong to. Test: `test/gitscan.test.sh`.
- #22 f: `/approve` asks "Is <precondition> done?" for `gated (precondition: …)` steps (Done → `precondition met <date>`); autopilot SKILL.md: `approved` no longer lifts a precondition.
- #23 b: `permgate.sh` writes a `kind: permission` packet listing every uncovered rule for queued steps and denied `[~]` steps (`retry: yes`), once per step. Test: `test/permgate.test.sh`.
- #21 f: static `sensors/deps.sh`: npm audit high/critical (impact 4), npm/uv outdated patch/minor (impact 2), majors tagged `never_auto`, pip-audit when available. Test: `test/deps.test.sh`.
- #21 h: `sensors/live.md`: scout clicks through the page at 375/1280 × light/dark (≤25 interactions), never POSTs (`/edit`, `/wake`, post forms), shots in `.autopilot/shots/live/`.
- #21 i: `tidy.sh` closes all-done parents, archives old done items listed in CHANGELOG to `todo.done.md`, renumbers `## Plan`; `sensors/todo.md` reviews the plan for duplicates, missing tests, stale blocks. Test: `test/tidy.test.sh`. `test/due.test.sh` "no sensor file" case now uses a fake sensor (shared `deps.sh` exists).
- #21 j: static `sensors/ci.sh`: failed `gh run list` runs (impact 5, first error line) and `ci-no-test-workflow` when no workflow runs tests. Test: `test/ci.test.sh`.
- #22 b: `state.sh` parses both step forms via `todo.awk`; approved-with-precondition steps → `gated (precondition: …)`, free-text needs → `gated (needs: …)`; #24 b folded in: dated-future → `not before <date>` (`STATE_TODAY`), `inline` → `inline (run /next)`, human steps → `gated (human)`; `starved.sh` skips the first two. Test: `test/state.test.sh`.
- #22 c: `sched.sh` parses both step forms; #24 c folded in: a step without `Files:` gets paths inferred from backticked tokens that exist in the repo (runs solo only when none); stdin read only when piped. Ultrafactory picks 4 steps instead of 1. Test: `test/sched.test.sh`.
- #22 d: `ready.sh` parses both step forms and `## #N` titles. Test: `test/ready.test.sh`.
- #22 e: `reorder.sh` skip/move/retry work on `- [ ] **b5. x**` steps; step ids accept `[a-z][0-9]*`. Test: `test/reorder.test.sh`.
- #24 a: `todo.awk` `item()` accepts padded/lettered numbers (`000003a.`) and takes the first `#N` on `##` headers; fixes ultrafactory steps of #174–#181 being filed under #173. Test: `test/todo-awk.test.sh`.
- #21 e: static `sensors/code.sh`: per `stack.sh` line runs tests/lint (node: npm test/lint, tsc; uv: pytest, ruff; shell: `bash -n` + `test/*.test.sh`), one finding per failing command, fp stable across digit changes. Test: `test/code.test.sh`.
- #21 g: static `sensors/self.sh` mines `.autopilot/` (repeated blocked reasons, repeated log.md failures, stale why-idle, Tracebacks/errors, steps picked ≥3× unshipped); `self-<md5>` fps, max 5. Test: `test/self.test.sh`.
- #22 a: `claude-workflow/skills/autopilot/todo.awk`: shared gawk parser (`step()`, `item()`, `needs()`, `precond()`) for both `   a. [ ] **x**` and `- [ ] **a. x**` step forms. Test: `test/todo-awk.test.sh` (18 checks).
- #23 a: `perms.sh <id>` prints a step's uncovered `Bash(<cmd> *)` rules (from backticked commands and denied `Blocked:` lines) against `allow.base`, `.autopilot/allow.txt` and `.claude/settings*.json`; `allow.base` = the tick allowlist. Test: `test/perms.test.sh`.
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
