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
- **Commit squashing** — all cycle commits squashed into one clean commit before the final
  push. Subject is `[task-id] task title`, body lists each cycle's LLM summary.
  Force-pushed with `--force-with-lease` so the open PR updates cleanly.
- **Syntax validation** — every `.py` file written or edited is validated with `ast.parse()`
  before the commit. Errors are surfaced as virtual tool failures (same format as real tool
  failures) and fed into the same fix loop, so they get corrected without an extra cycle.
- **Planning pass** — `plan_task(task, repo_map)` runs before `implement()`. Returns
  `{files_to_touch, new_files, approach, notes}`. Full file content is loaded only for
  planned files (keeps implement context small). Configurable separate model via
  `[models] plan` in `.orchestrator.toml` or `--plan-model`. Disable with `--no-plan`.
  Own module (`orchestrator/planner.py`) with 15 unit tests.
- **Edit granularity** — all three system prompts (`IMPL_SYSTEM`, `FIX_SYSTEM`, `TOOL_FIX_SYSTEM`)
  now instruct the LLM to prefer many small edits over one large block (≤ 15 lines per search).
  `split_large_edits()` in `editor.py` catches any oversized edit that slips through and calls
  the LLM to break it into focused pieces before applying. Falls back to the original if
  splitting fails. Configurable via `MAX_EDIT_SEARCH_LINES` (0 = disabled). 13 unit tests.
- **Tool-use / agentic context fetching** — ReAct loop in `orchestrator/agent_loop.py`.
  Each round the LLM either calls a tool or produces final output. Eight tools:
  `get_code`, `get_function`, `get_lines`, `search_file`, `search_repo`,
  `run_command` (gated by `allow_run_command`), `run_tests`, `run_linter`.
  Tool subsets per phase: plan (read-only), implement (all), review (read-only).
  Enable with `--agent-tools` or `[agent] tools_enabled = true`. Tune with
  `--agent-max-rounds` / `[agent] max_rounds`. 32 unit tests in `tests/test_tools.py`.
- **Project auto-detection** — `orchestrator/autodetect.py` scans the work directory
  and immediate subdirectories on startup. Detects Python (uv/poetry/pipenv/pip),
  Node.js (pnpm/yarn/bun/npm), Arduino/ESP32 (PlatformIO, ESP-IDF, arduino-cli),
  and Makefile stacks. Monorepo-aware: deduplicates root stacks when same type found
  in subdirs. Detected test/lint commands auto-populate `CYCLE_TOOLS` (explicit config
  wins). Compact `## Project Stack` block injected into every `implement()` prompt.
  Disable with `--no-detect`. 44 unit tests in `tests/test_autodetect.py`.

---

## Remaining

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

### 5. ✅ Tool-use / agentic context fetching — DONE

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

### 7. ✅ Edit granularity: multiple small blocks per file — DONE

---

### 8. Model-specific prompt tuning (low effort, incremental gain)

**Problem:** the same prompt is sent to all Ollama models. Reasoning models
(QwQ, DeepSeek-R1) benefit from explicit chain-of-thought hints; instruction models
benefit from stricter output constraints.

**Fix:** detect model family from `config.MODEL` and select from a small set of
prompt variants. At minimum: a "reasoning model" variant that allows a `<think>`
block before the JSON, and a "base model" variant that suppresses it.
