---
name: approve
description: Clear autopilot gates interactively: walk through .autopilot/gates packets, ask the user, and mark steps approved or skipped. Use for "/approve", "clear the gates", "what is autopilot waiting on".
model: haiku
---

# Approve gates (main session; interactive; edits todo.md and .autopilot/gates only)

1. `ls .autopilot/gates/*.md`; none → "No gates. Autopilot isn't waiting on you." Stop. Also list `## Review` entries awaiting yes/no. Also list packets named in `.autopilot/gates.later` marked `(later)`; remove names from `gates.later` whose packet is gone.
2. Group packets by kind. Read each packet (≤30 lines). For `content approval` and `## Review` entries show the actual text/diff first; the user judges that, not a summary.
3. `AskUserQuestion`, up to 4 questions per call, one per packet: `ask` as the question, options = `Approve (Recommended)` (if the packet recommends yes) / `Skip` / `Later` / `Change…`, evidence in the option description. For spend, put the estimate in the question text.
   For `kind: permission` (a tick was denied a command) the options are instead `Allow for autopilot (Recommended)` / `Allow always (settings.json)` / `Rewrite step` / `Skip` (fold `Later` into "Other").
   For `kind: commit` the options are instead `Approve (Recommended)` / `Edit` / `Do not commit`.
4. Apply answers:
   - **`kind: commit`** (written by `vipr pilot deliver`; `files:` and `message:` per group): Approve → per group `git add` only that group's `files:`, then `git commit -F` with its message; never push (push is the separate "Commit + push" option). Delete the packet, record the commit hashes on the CHANGELOG `#<id>` line, `touch .autopilot/WAKE`. Edit → the user's text replaces that group's `message:` in the packet, then ask once more with `Approve` / `Do not commit` only. Do not commit → delete the packet, leave the files dirty (gitscan reports them), `touch .autopilot/WAKE`.
   - **`kind: permission`**: Allow for autopilot → append each `rules:` line of the packet to `.autopilot/allow.txt` (this user-approved answer is the only writer; if the write is refused, print the rules to paste instead). If `retry: yes`, append `{"op":"retry","id":"#<N><l>"}` to `.autopilot/commands/edits.jsonl` (applied by `vipr pilot reorder`). Delete the packet, `touch .autopilot/WAKE`. Allow always → print the exact `permissions.allow` JSON lines for `.claude/settings.json` (never edit it), then same as Allow for autopilot. Rewrite → the user's text replaces the step's command / Done-when, step stays `[ ]`, delete the packet, `touch .autopilot/WAKE`. Skip → `[~] skipped <date>`, delete the packet. Later → as below. While the packet exists `vipr pilot sched` does not pick the step.
   - Approve → append `approved <date>` to the step in todo.md; for `## Review` entries mark `[x]`; delete the packet. For **spend/prod write**, approval only unlocks the step: the next autopilot tick runs it, never this skill.
   - Skip → mark the step `[~] skipped <date>`, delete the packet.
   - Later → leave the packet and the step untouched; append `<packet> <YYYY-MM-DD>` (today) to `.autopilot/gates.later` (one per line; a bare name is legacy and never expires; entries older than `LATER_SEC`, default 24h, stop filtering the starved re-ask). Later never deletes anything.
   - Change → edit the step text as given, delete the packet.
5. Packets with `kind: design` aren't yours: leave them for `/design`. If no packets remain, `touch .autopilot/session.done` (`vipr pilot` then closes this session and resumes ticks; skip when gates remain).
6. **`starved` event** (hub; with no event text (by-hand / on-idle runs) take the input from `vipr pilot starved`: no runnable step, only blocked ones; event lists `<id> <name> [<kind>]`): `AskUserQuestion`, ≤4 candidates, one question each: "I'm going to work on <id> <name> (<why blocked>): ", options `Accept (Recommended)` / `Skip` / `Other…`, except per kind: `retry` (failed / `[~]`) → `Retry as is (Recommended)` / `Rewrite or split` (run `/todo` on the step with the user's text) / `Skip`; `unblock` (needs user) → question = the step's `needs user: <q>` text verbatim, options = 2-3 concrete answers drawn from the step + Other for free text; write `answered <date>: <answer>` into the step, drop its `## Questions` line, set `[ ]`. Other on any kind = the user's text edits the step. Skip ids already in `.autopilot/gates.later` (reuse it for Later; never delete). Outcomes:
   - Accept → gated (not precondition): append `approved <date>` to the step in todo.md; failed-review / needs-user: run the `/unblock` flow for that step.
  - Blocked why starts `gated (precondition:` → `AskUserQuestion` "Is <precondition> done?", options `Done (Recommended)` / `Not yet` / `Skip`. Done → append `precondition met <date>` to the step in todo.md; Not yet → leave it; Skip → `[~] skipped <date>`.
   - Skip → mark `[~] skipped <date>`.
   - Other → edit the step per the user's text (step stays unapproved unless the text says so).
   Then always `touch .autopilot/WAKE` (every option, incl. Skip/Other) so the next tick re-picks.
7. Output ≤5 lines: n approved, n skipped, `→ next autopilot tick runs: <ids>`.
