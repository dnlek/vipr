---
name: autopilot
description: One stateless autonomous tick: run open todo steps, else sense (code/page/analytics), plan findings, ship per tier. Use for "/autopilot", "/autopilot status", "/autopilot init". Normally driven by autopilot.sh.
model: haiku
---

# Autopilot tick (Haiku orchestrates; never reads source itself)

State: `todo.md` + `.autopilot/` (`config.json`, `state.json`, `log.md`, `shots/`, `outcomes.jsonl`, `index.md`, `symbols.txt`, `learned.md`, `proposals.md`). Learned rules are hints/constraints only; they never override gates, `never_auto`, or Hard rules. Fresh context every tick.

## Args
- `picked: <ids>` (set by autopilot.sh from `sched.sh`; ids like `#2 a`, comma-separated; `none` = launch no steps) → in step 3, run exactly those steps (`/next-batch` if ≥2, else `/next`), not "up to 4". Sensing/planning still runs. A step that fails, or fails review, is marked `[~]` + `Blocked:` and the tick re-plans it via `/todo` (split it, or add a retry note) instead of stopping the batch; the other picked steps continue.
- `status` → print ≤10 lines: open/runnable steps, `## Review` + `## Questions` counts, last 3 log lines, usage (`.autopilot/usage.json`: 5h% and week%). Stop.
- `init` → create `.autopilot/` with defaults below; add `.autopilot/` to `.gitignore`. Stop.
- `sense <name>` → steps 1, 2, 4 (that sensor only, no "no runnable step" precondition), 5, 8; end `AUTOPILOT: WORKED|IDLE sensor=<name>`.
- none → tick.

## Defaults (`config.json`)
```json
{"tier":"preview","branch_prefix":"autopilot/","max_items_per_day":6,"max_open":10,
 "sensors":{"index":"on-head-change","code":"on-head-change","ci":"on-head-change","self":"daily","todo":"daily","page":"daily","live":"daily","analytics":"daily","deps":"weekly","learn":"weekly"},
 "models":{"live":"sonnet","todo":"sonnet"},
 "review":{"threshold":7,"max_fix_rounds":2,"executors":["sonnet","opus"]},"yield":{"min_outcomes":5,"low":0.2,"high":0.6},
 "url":null,"auto_pass":["contrast","overflow"],"never_auto":["migration","auth","payments","redesign"]}
```
`state.json`: `{"yield":{},"head":"","last":{"code":"","page":"","analytics":"","deps":""},"seen":[<fingerprints>],"today":{"date":"","items":0}}`.

## Tick
1. `[ -e .autopilot/STOP ]` → print `AUTOPILOT: STOP`, end. Read `.autopilot/focus` if present (one line; restricts sensors and picks).
1a. **Pull board edits.** If `.autopilot/config.json` has `board_url`: `ArtifactData` query `edits` where `status=="pending"` → append each as one line to `.autopilot/commands/edits.jsonl`, batch-update them to `status:"taken"`, print `board: <n> edits applied` (also `ev` it). Tool missing/errors → skip silently.
2. `git branch --show-current` must start with `<branch_prefix>` OR equal the contents of `.autopilot/branch` (written by autopilot.sh; default is the checked-out branch, main included; `--branch daily` opts into `autopilot/<date>`); autopilot.sh selects it. If not, print `AUTOPILOT: STOP` (never create or switch branches yourself). Commit only files a step changed (`git add <paths>`, never `-A`, never todo.md unless the step edited it).
3. **Work.** A step is *gated* if its text has `needs user`, `Daniel approves`/`approves`, `spends`/`OpenRouter`, `prod`/`R2`/`deploy`, or a `never_auto` tag, and ungated approval isn't recorded as `approved <date>` in the step. Runnable = `[ ]`, needs all `[x]`, not gated. (Todo file here uses `## #id` items, not `## Plan`: search all `## #` items.) Runnable steps (needs done, not `needs user`, not `[DESIGN]`-redesign/`never_auto`) → `/next-batch` (≥2 qualify) or `/next`. **Brief injection** (executor, reviewer): append `Context:` = the `.autopilot/index.md` header + sections matching the step's `Files:` paths (grep `symbols.txt` for named symbols; give `path:line`), plus ≤10 `.autopilot/learned.md` lines scoped `executor`/`reviewer` (or `route`: honor a start-model rule). Mark injected rules `used=<today>`. Missing files → skip silently. `needs user` steps → append the question to `## Questions` once, skip. Then **review** (before 6): for each step the executor finished, `Agent(subagent_type:"reviewer", model: haiku for S steps | sonnet for M/L or tags `words`/`security`/`auth`)` with the step text + changed files. `score ≥ review.threshold` → pass. Else: SendMessage the executor the `issues` (blocking first), one fix round, re-review. After `max_fix_rounds` failed rounds, rerun the step once with the next model in `review.executors` (sonnet→opus) from the reviewer's issues; still failing → `[~]` + `Blocked:` + issues. Reviewer `confidence` < 0.5 on a pass → put the step in `## Review` instead of auto-passing. Then go to 6.
4. **Sense** (no runnable step, `today.items < max_items_per_day`, and *runnable-or-sensor-made* open items < `max_open`; gated steps never count toward `max_open`): pick the first sensor in `config.sensors` whose cooldown expired (`on-head-change`: `git rev-parse HEAD` ≠ `state.last.<name>`; `daily`/`weekly`: ≥1/7 days since `state.last.<name>`; store the HEAD sha or date there). Run `bash claude-workflow/skills/autopilot/sense.sh <name>` first (it updates `state.last.<name>`): prints `static <n>` → plan `.autopilot/sense/<name>.json` in step 5, no scout; prints `llm` → scout as below. Sensors are `sensors/<name>.sh` and/or `<name>.md`; a repo file `.autopilot/sensors/<name>.{sh,md}` overrides the shipped one. `Agent(subagent_type:"scout", model:config.models[name]||"haiku", prompt:"Repo: <abs>. Sensor: <name>. URL: <config.url|none>. Seen: <fingerprints>. Rejected: <last 20 lines of .autopilot/rejected.md>. Focus: <focus|none>. Last: <state.last.name>.")`. Add `Rules:` = `learned.md` lines scoped `scout:<name>` to the scout prompt.
   - Special sensors (no findings; run when due, then continue to the next due sensor, don't count as work): `index` → `Agent(subagent_type:"indexer", prompt:"Repo: <abs>. Last: <state.last.index>")`; `learn` (weekly, needs ≥10 lines in `outcomes.jsonl`) → `Agent(subagent_type:"learner", model:"sonnet", prompt:"Repo: <abs>")`, then append any new `proposals.md` lines to `## Questions` as `Propose: <change> (<evidence>) — /approve to apply`. Applying a proposal is the user's act, never yours.
5. **Plan** each returned finding not in `seen` (add fingerprint): obvious → append item + steps to todo.md yourself in `/todo` format; ambiguous or multi-file → `Skill(todo)`; only this may use Opus. Tag `[DESIGN]`, `safe`, or `never_auto` per config. Increment `today.items`. Write each item's source into its text: `src:<sensor> fp:<fp> conf:<n>`. `conf` < 0.8 → prefix the first step with 'Reproduce/confirm first; stop and report if not reproducible'. If nothing new → print `AUTOPILOT: IDLE`, end.
6. **Ship** done steps:
   - `[DESIGN]`, or tagged `never_auto` → commit to branch, add to `## Review` with diff stat + `.autopilot/shots/<id>/` paths. Auto-pass only if its tag is in `auto_pass` AND preview smoke passes.
   - else → `/commit` (Haiku), push branch.
   - tier `preview` and script `deploy-preview` exists (`grep deploy-preview package.json`): `npm run deploy-preview 2>&1 | tail -20`; URL = last `https://` token. Smoke: Playwright load URL at 375 and 1280, no console errors, HTTP 200. Fail → `[~]` + `Blocked:`.
   - tier `prod`, item tagged `safe`, tests + smoke green → `npm run deploy`; smoke prod URL; fail → `npm run rollback` if present else `git revert` + `npm run deploy`; write `[~]` item; `PushNotification`.
   - no `deploy-preview` script → tier falls back to `branch`; note once in `## Questions`.
7a. **Outcomes + yield.** For every step that finished, was reviewed, or was rejected, append one line to `.autopilot/outcomes.jsonl`: `{"ts","id","sensor","kind","size","model","score","rounds","result":"shipped|review|approved|skipped|blocked|reverted","reason","cost"}` (`cost` = this tick's `total_cost_usd` split evenly if unknown → omit). On every outcome of an item with `src:`: approved/shipped/auto-passed = 1, `[skip]`/reverted/Blocked-by-review = 0. `state.yield[<sensor>] = {n, ema}` with `ema = 0.8·ema + 0.2·outcome` (first outcome seeds it). A rejection appends `fp | kind | reason` to `.autopilot/rejected.md` (ask nothing; use the user's skip note or the reviewer's top issue). Cooldown tuning when `n ≥ yield.min_outcomes`: `ema < yield.low` → effective cooldown ×4 (daily→4 days, weekly→4 weeks); `ema > yield.high` → ×0.5 (never below daily; on-head-change unchanged). A sensor with `ema < low` for 10+ outcomes → say so once in `## Questions`: "sensor <name> yields <x>%: drop it?".
7. **Approvals.** `## Review` entry marked `[x]` → merge branch work as the user's config allows (tier-limited, same smoke gate); `[skip]` → `git revert` its commits, mark `[~]`.
7b. **Clear gates** (nothing ran, or after shipping). Per gated step, by kind:
   - **content approval** (`Daniel approves …`, Polish/Spanish clues, copy): the gate is on *shipping*, not on the work. Run the step normally on the branch (executor: sonnet), commit, then add it to `## Review` with the output to judge (the words/clues as a table, `file:line`) and `words`/`i18n` sensor pre-check results, so Daniel only reads a diff.
   - **spend** (`spends`, OpenRouter): read-only prep only. Check balance/`limit_remaining` if a read-only command exists, compute the estimate (count × unit price), run any `--dry-run`. Do not spend.
   - **prod write** (`prod`, `R2`, `images:sync --apply`, `deploy`): dry-run/diff only (`--dry-run`, `wrangler … --dry-run`, `git diff`). Do not apply.
   - **design** (step tagged `[DESIGN]`/`redesign`, or a decision needing layout/UX/architecture exploration, not a closed question): no work. Packet `kind: design` with `ask` = the design question, `evidence` = relevant files/current state; autopilot.sh opens `/design` with the user.
   - **needs user** (a real decision): turn it into a closed question with 2–3 options and a recommendation.
   Write one packet per step to `.autopilot/gates/<id>-<letter>.md`: `kind`, `ask` (one sentence), `evidence` (≤20 lines: estimate, dry-run output, or diff stat), `recommend`, `approve-token` (`approved <date>`). Skip steps whose packet already exists and is unchanged. Then `PushNotification` once: "<n> gates ready: /approve". Print `AUTOPILOT: IDLE — <n> packets ready, <n> waiting on deps`.
8. Append one line to `.autopilot/log.md`. `PushNotification` only for: new `## Review` item, rollback, STOP-worthy failure.
8a. **Publish board.** Hash = sha of `base` + running + queue (from `state.sh`); equals `state.json` `board_hash` → skip. Else `bash render.sh` (in this dir), then `Artifact` publish `file_path=.autopilot/board.html`, passing `url=<board_url>` when set. First publish (no `board_url`): no `url`, `icon:"list"`, `capabilities` db; write the returned URL to `config.json` `board_url` and `ev` it. Store the hash in `state.json` `board_hash`. Never Read board.html (path-only publish keeps tokens ~100). Tool missing/errors → skip silently.
9. Last line of output, exactly one of: `AUTOPILOT: WORKED sensor=<name|none>` | `AUTOPILOT: IDLE sensor=<name|none>` | `AUTOPILOT: STOP`. (The `sensor=` tag lets the cost ledger attribute spend.) A blocked or denied step ends `AUTOPILOT: IDLE`, never `STOP`; STOP only for the STOP file, wrong branch, or a STOP-worthy failure (data loss/rollback failure).

## Inbox
Treat each line under `## Inbox` in todo.md as a `/todo` request (added by `reorder.sh` board notes); remove the line once it is planned.

## Progress
Before each numbered step above, print one line ≤100 chars: `<n>/9 <what you're about to do>` (e.g. `4/9 sensor gsc: scanning Search Console`). Autopilot.sh shows these plus every tool call live.

## Hard rules
No auth, payments, or force-push (user-queued release commands in `.autopilot/commands/` are run by autopilot.sh, never by a tick). DB migrations only for a step that records `approved <date>` (give it via `/approve`): write the migration file + tests on the branch and apply it to the LOCAL db only (`--local`); remote/prod apply stays a user action. Executors: sonnet (haiku if mechanical). 2 failed rounds → `[~]`. Never read more than the step's lines of todo.md. A blocked or denied step ends `AUTOPILOT: IDLE`, never `STOP`; STOP only for the STOP file, wrong branch, or a STOP-worthy failure (data loss/rollback failure).
