---
name: approve
description: Clear autopilot gates interactively: walk through .autopilot/gates packets, ask the user, and mark steps approved or skipped. Use for "/approve", "clear the gates", "what is autopilot waiting on".
model: haiku
---

# Approve gates (main session; interactive; edits todo.md and .autopilot/gates only)

1. `ls .autopilot/gates/*.md`; none → "No gates. Autopilot isn't waiting on you." Stop. Also list `## Review` entries awaiting yes/no. Also list packets named in `.autopilot/gates.later` marked `(later)`; remove names from `gates.later` whose packet is gone.
2. Group packets by kind. Read each packet (≤30 lines). For `content approval` and `## Review` entries show the actual text/diff first; the user judges that, not a summary.
3. `AskUserQuestion`, up to 4 questions per call, one per packet: `ask` as the question, options = `Approve (Recommended)` (if the packet recommends yes) / `Skip` / `Later` / `Change…`, evidence in the option description. For spend, put the estimate in the question text.
4. Apply answers:
   - Approve → append `approved <date>` to the step in todo.md; for `## Review` entries mark `[x]`; delete the packet. For **spend/prod write**, approval only unlocks the step: the next autopilot tick runs it, never this skill.
   - Skip → mark the step `[~] skipped <date>`, delete the packet.
   - Later → leave the packet and the step untouched; append the packet name to `.autopilot/gates.later` (one per line). Later never deletes anything.
   - Change → edit the step text as given, delete the packet.
5. Packets with `kind: design` aren't yours: leave them for `/design`. If no packets remain, `touch .autopilot/session.done` (autopilot.sh then closes this session and resumes ticks; skip when gates remain).
6. Output ≤5 lines: n approved, n skipped, `→ next autopilot tick runs: <ids>`.
