# Lopr Improvement Plan

Remaining gaps vs. cutting-edge AI coding tools (Cursor, Aider, SWE-agent).
Listed in priority order by quality impact.

---

## Done

- **Search/replace edit format** — LLM produces targeted edits, not full-file rewrites.
  Fallback chain: exact → normalized whitespace → fuzzy (difflib) → LLM retry.
- **Repo map** — AST-parsed signatures injected into every prompt. LLM knows what exists
  without receiving full file bodies.
- **Cycle tools + fix loop** — linter/test/build commands run after each cycle.
  Failures are hard data fed back to LLM for immediate correction (up to N attempts).
  Tool results also visible to all LLM reviewers.
- **Gitignore filter** — LLM-generated paths checked with `git check-ignore` before write.

---

## Remaining

### 1. Commit squashing before PR (high impact, low effort)

**Problem:** the PR history shows every review cycle as a separate commit
(`[issue-23] cycle 1: ...`, `[issue-23] cycle 2: ...`). Reviewers see noise, not intent.

**Fix:** after the task loop ends, squash all task branch commits into one before
pushing and creating the PR. In `run_task()`, after the loop:

```python
git rebase --autosquash -i <base_branch>
# or:
git reset --soft <base_branch>
git commit -m "<clean summary from last cycle>"
```

The commit message should be the final `result["summary"]` plus a brief body
listing what changed, not cycle logs.

---

### 2. Syntax validation before write (low effort, eliminates a class of bugs)

**Problem:** the LLM can produce syntactically invalid Python. It gets committed,
linters flag it, the fix loop runs — but it would be faster to catch it before writing.

**Fix:** in `write_files()` (or after `apply_edits()`), for every `.py` file written,
run `ast.parse()`. If it raises `SyntaxError`, skip the write and log the error.
Return it as a "virtual" tool failure so `apply_tool_fixes` can correct it without
needing a separate re-run cycle.

---

### 3. Planning pass before implementation (medium effort, medium impact)

**Problem:** `implement()` jumps straight to code. For tasks that touch multiple
files the LLM sometimes heads in the wrong direction, requiring more review cycles
to correct.

**Fix:** add a `plan()` step before `implement()`:

```
plan(task, repo_map) -> {"files_to_touch": [...], "approach": "..."}
```

Output is a short JSON: which files need changes and why. Include this plan in the
`implement()` prompt so the LLM starts with correct scope.

Use a cheaper/faster model for the plan call if supported.

---

### 4. Symbol-graph-weighted repo map (medium effort, high impact at scale)

**Problem:** `build_repo_map()` produces a flat alphabetical list truncated by
character count. For larger codebases the most important files may be cut off while
less relevant ones appear.

**Fix:** build a symbol reference graph (file A imports/calls symbols from file B →
edge A→B). Run PageRank over the graph. Weight the map output by PageRank score so
the most load-bearing modules appear first and survive truncation.

Reference: aider's repo-map uses this approach. tree-sitter gives better symbol
extraction than `ast` alone (handles references, not just definitions).

---

### 5. Tool-use / agentic context fetching (high effort, highest quality ceiling)

**Problem:** `implement()` pre-builds context from the repo map + explicit files.
The LLM cannot ask "show me the body of `Config.__init__`" — it only gets what
was decided upfront.

**Fix:** switch to a tool-use loop where the LLM has callable tools:

- `read_file(path)` → full file content
- `read_function(path, name)` → specific function body
- `search_code(query)` → BM25 or embedding search over codebase
- `run_command(cmd)` → arbitrary shell command (sandboxed)

The LLM calls tools until it has enough context, then produces edits. This is how
Devin, SWE-agent, and Claude Code work. Requires an Ollama model with reliable
tool-use support (function-calling mode), or a prompt-based simulation using
a ReAct loop.

---

### 6. Multi-model pipeline: architect + coder (medium effort)

**Problem:** the same model plans, writes code, and reviews. A large reasoning model
is expensive for simple edits; a small model lacks capability for complex planning.

**Fix:** configurable model per phase:

```toml
[models]
plan    = "qwen3:32b"   # slow, smart
implement = "qwen3:8b"  # fast, cheap
review  = "qwen3:32b"   # slow, thorough
```

Aider calls this "architect + editor" mode.

---

### 7. Edit granularity: multiple small blocks per file (low effort)

**Problem:** a single large `{"search": ..., "replace": ...}` block spanning a whole
function is harder to match exactly than three small focused blocks (one per changed
line/expression).

**Fix:** update `IMPL_SYSTEM` and `TOOL_FIX_SYSTEM` to instruct the LLM to
prefer small, focused edit blocks — one per logical change — rather than one large
block per file. Validate at parse time: reject any `search` block longer than N lines
and ask for re-split.

---

### 8. Model-specific prompt tuning (low effort, incremental gain)

**Problem:** the same prompt is sent to all Ollama models. Reasoning models
(QwQ, DeepSeek-R1) benefit from explicit chain-of-thought hints; instruction models
benefit from stricter output constraints.

**Fix:** detect model family from `config.MODEL` and select from a small set of
prompt variants. At minimum: a "reasoning model" variant that allows a `<think>`
block before the JSON, and a "base model" variant that suppresses it.
