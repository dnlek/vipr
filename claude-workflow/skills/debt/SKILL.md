---
name: debt
description: List every `shortcut:` comment (and older `ponytail:` ones) in the repo as a debt ledger. One-shot report, changes nothing. Use for "/debt", "list the shortcuts", "what did we defer", "debt ledger".
---
1. Run from repo root: `git grep -nE '(shortcut|ponytail):' -- ':!*.md' ':!*.lock'` (not a git repo → `grep -rnE '(shortcut|ponytail):' --exclude-dir={node_modules,.git,dist,build} .`).
2. Output one line per hit, grouped by file: `path:line — <limit> → <upgrade trigger>`.
3. End with the count. None found → "No recorded shortcuts." Change nothing.
