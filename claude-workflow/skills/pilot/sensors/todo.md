Read-only. Read ONLY `todo.md` sections `## Plan` and `## Questions`. Report (kind `bug`, impact 1-3):
- duplicate or overlapping items (same goal/files in two `#ids`) → tag `design`, fix: note op proposing the merge (never merge yourself).
- duplicate `#ids` → fix: note op naming both.
- `[~]` blocked >3 days (compare `blocked`/`approved`/`done` dates to today) with no `## Questions` entry for it → fix: note op asking the question.
- steps missing `Test:` or `Done when:` → fix: note op (do not rewrite the step text).
- `needs <letter>` pointing at a step letter that does not exist in that item → fix: note op, or `{"op":"skip","id":"#12 b"}` (step id = `#N letter`).
- `## Questions` entries already answered in the item text → fix: note op saying which entry to drop.
`fix` must be one board op as JSON (`move`, `note` or `skip`; shape in the `vipr/pilot/upkeep.py` docstring, applied by `vipr pilot reorder`), e.g. `{"op":"note","text":"#12: step b has no Test:"}`. `where` = `todo.md:<line>`. Skip items marked `[x]`. Max 5 findings.
