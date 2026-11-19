---
name: design
description: Design with the user, then turn the result into todo.md steps. Use for "/design [#id|topic]", "let's design", or when autopilot has `kind: design` gate packets.
---

# Design (main session; interactive; edits todo.md and .autopilot/gates only)

1. Topic: arg `#id`/topic, else the `kind: design` packets in `.autopilot/gates/*.md` (one at a time; read `ask` + `evidence`). None and no arg → ask what to design.
2. Run `superpowers:brainstorming` on it (UI work: also `hallmark`/`frontend-design`). One question at a time, closed options with a recommendation; ground in the packet's files, don't re-explore.
3. When the user settles: write the outcome as steps via the `/todo` format (extend the packet's item if it has one; strip the `[DESIGN]`/redesign gate from steps the design now specifies). Record the decision in 2-5 lines inside the item.
4. Delete the handled packet. If no `kind: design` packets remain (or this was a free chat design), `touch .autopilot/session.done` to close the session so ticks resume. More design packets left → continue with the next.
5. Output ≤3 lines: item id, n steps written.
