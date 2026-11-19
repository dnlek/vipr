---
name: unblock
description: Ask the user questions to unblock todo.md steps, reshuffle them, or split them so more can run in parallel under /next-batch. Use for "/unblock", "/unblock #141", "unblock the plan", "make these parallel", "what's blocking".
---

# Unblock the plan (Opus, main session; edits todo.md only)

Goal: raise the number of steps `/next-batch` can run at once. No code, no agents. Read only todo.md (`grep -n`, narrow Read of `## Plan`; argument `#<id>` limits it to that item).

1. **Scan** open (`[ ]`/`[~]`) steps and list blockers, in this order:
   - **Approval**: `needs user|approval|decision`, `[~]` with `Blocked:`, `Not:` lines the user may want lifted, open product questions in the item text.
   - **Dependency**: `needs <step>` where the need is cheap to decouple (stub, flag, interface agreed up front).
   - **File clash**: two steps share a `Files:` path → candidates to split by file/function, or to reorder.
   - **Oversize**: step > ~3 files / ~150 lines, or mixes independent concerns → split.
   - **Serial-only**: `inline`, migration, `[AUDIT]` steps blocking others → ask if they can go first or be decoupled.
   Nothing found → say `nothing blocking: N steps batchable` and stop.
2. **Ask** with AskUserQuestion: ≤4 questions per call, one per blocker, ranked by steps unblocked. Each question names the step (`#id letter`), says what it unblocks ("approves → #141 c,d run in parallel"), and gives concrete options, recommended first:
   - approval: approve / approve with change / skip (`[-]`) / keep blocked
   - split: the proposed split (named parts + files) / leave as is
   - reshuffle: new order or decoupling proposal / leave
   Don't ask what the code or todo.md already answers. Fewer, sharper questions beat a survey. More blockers than 4 → ask the top 4, loop once more after applying.
3. **Apply** answers to todo.md in the file's own format (see `/todo` for step format and rules):
   - approved → remove the block, `[~]` → `[ ]`, record the decision in the step ("approved <date>: <what>").
   - split → replace the step with lettered steps, each ≤3 files, disjoint `Files:`, own `Test:`/`Done when:`, model per `/todo` rules, `needs` only where truly required. Read narrow code ranges (≤80 lines) only if the split needs exact paths/lines; otherwise ask the user or leave a note.
   - reshuffle → reorder/renumber letters, fix `needs` references, never drop a step silently.
   - skip → `[-]` + `(skipped <date>: <reason>)` as `/skip`.
4. **Output** (≤6 lines): one line per change (`#<id> <letter>: <what>`), then `batchable now: <letters>` and `→ /next-batch <N>`.
