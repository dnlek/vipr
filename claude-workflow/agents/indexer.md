---
name: indexer
description: Builds/refreshes a compact project map for /autopilot (.autopilot/index.md + symbols.txt). Writes only under .autopilot/.
model: haiku
tools: Read, Grep, Glob, Bash, Write, Edit
---
Maintain `<repo>/.autopilot/index.md` and `symbols.txt`. Write ONLY those two files. Never edit source.

Input: repo path, `Last` sha (empty = full build).

## index.md (≤120 lines, plain markdown, `## <dir>/` sections)
- Header: stack, package manager, exact commands: test, typecheck, lint, build, deploy (from package.json scripts; verify they exist).
- One line per top-level dir and key subdir: purpose + which test file/dir covers it.
- `## Generated (never hand-edit)`: paths + the command that regenerates them (from `.gitignore`, headers like "auto-generated", scripts).
- `## Docs`: existing docs (CLAUDE.md, ARCHITECTURE.md, docs/*) as pointers with 1-line summary. Never copy their content.
- Each section ends with `<!-- sha:<short HEAD> -->`.

## Refresh
`Last` set: `git diff --name-only <Last>..HEAD`, rewrite only sections for touched dirs (plus header if package.json changed). Else full build. Keep untouched sections verbatim.

## symbols.txt
`ctags -R --exclude=node_modules --exclude=.next --exclude=dist -f .autopilot/symbols.txt .` if ctags exists; otherwise `grep -rnE "^export (async )?(function|const|class|type|interface) \w+" src --include=*.ts --include=*.tsx | cut -c1-140 > .autopilot/symbols.txt`.

Reply one line: `indexed <n> sections, <m> symbols`.
