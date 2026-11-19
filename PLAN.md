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
  `[models] plan` in `.vipr.toml` or `--plan-model`. Disable with `--no-plan`.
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
  On by default; disable with `--no-agent-tools` or `[agent] tools_enabled = false`. Tune with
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

---

### 9. Review planner: diff-driven reviewer selection (medium effort, high impact)

**Problem:** `run_all_reviews()` always fires all six perspectives (security,
architecture, code_quality, qa, design, generic) regardless of what changed.
A 2-line config tweak gets a full security + architecture + QA review. A pure
test file addition gets design + architecture scrutiny it doesn't need. This
wastes tokens, slows cycles, and dilutes actionable signal with low-relevance
feedback.

**Fix:** add a `plan_reviews(diff, task, repo_map)` step that runs **before**
`run_all_reviews()`, mirroring the existing `plan_task()` / `planner.py` design:

```python
# orchestrator/review_planner.py
def plan_reviews(diff: str, task: dict, repo_map: str) -> dict:
    """Return {perspectives, priority_files, focus_notes}"""
```

**Output schema:**
```json
{
  "perspectives": ["security", "code_quality"],   // subset of all 6
  "priority_files": ["src/auth.py"],              // files deserving extra scrutiny
  "focus_notes": {                                // per-perspective guidance injected
    "security": "diff touches JWT decode path"   // into that reviewer's system prompt
  }
}
```

**Integration:**
1. Call `plan_reviews()` after `get_diff()`, before `run_all_reviews()`.
2. `run_all_reviews()` accepts optional `review_plan` param; filters `PERSPECTIVES`
   to the planned subset and injects per-perspective `focus_notes` into system prompts.
3. `priority_files` passed to each reviewer as highlighted context (already loaded
   via agent tools or inline content).
4. Store plan output in the cycle JSON alongside reviews (for debugging/tuning).

**Config:**
```toml
[review]
plan_enabled = true
plan_model   = ""     # falls back to [models] review, then MODEL
```
CLI: `--no-review-plan`.

**Diff classification heuristics the planner uses:**
- Auth/crypto/SQL/network paths → always include `security`
- New files or interface changes → include `architecture`
- Test-only diff → skip `architecture`, `design`; weight `qa` highest
- Frontend/template changes → include `design`; skip `security` unless
  user-controlled input is visible
- Config/infra changes → include `security`, `architecture`; skip `qa`

**Effort:** ~120 LOC + 15 unit tests (mirrors `planner.py` closely).

---

### 10. Review process: speed and quality optimizations

A collection of independent improvements, roughly ordered by ROI. Each can be
shipped independently.

#### 10a. Fast pre-screening with a small model (high ROI)

Run a cheap 3B–7B model as a "triage" pass before full reviewers. It outputs
a short list of suspicious line ranges and their severity. Full reviewers then
receive this triage report as additional context and can confirm, dismiss, or
escalate. If triage finds nothing suspicious, skip low-signal perspectives
(generic, design) entirely for that cycle.

Inspired by: speculative decoding — cheap model does the bulk of the work,
expensive model only re-evaluates flagged areas.

Config: `[review] triage_model = "qwen3:4b"`. Set to `""` to disable.

#### 10b. Cross-reviewer synthesis / meta-review (medium ROI)

After parallel reviewers finish, run a lightweight meta-review pass that:
- De-duplicates action items that multiple reviewers flagged identically
- Detects conflicts (reviewer A says "add caching", reviewer B says "remove it")
  and surfaces them as explicit trade-off notes rather than contradictory tasks
- Produces a single ranked action list for the fix pass to consume

Currently the fix pass sees all raw review outputs, which can contain
duplication and contradictions that confuse the LLM. This gives it clean signal.

Implementation: `synthesize_reviews(reviews: list[dict]) -> dict` in
`reviewer.py`, called at the end of `run_all_reviews()`. Low temperature (0.1).

#### 10c. RAG-enhanced reviewer context (medium effort)

Maintain a small vector store (sqlite-vec or hnswlib, no infra required) of
past review findings indexed by code pattern. Before each review, retrieve the
top-k most similar historical findings and inject them as "historical precedents"
into the reviewer's system prompt.

Effect: reviewer is primed with patterns that caused bugs before in *this*
codebase, not just generic knowledge. Gradually teaches itself the project's
specific failure modes.

Research basis: retrieval-augmented generation (RAG) for code review is
validated in the CodeReviewer (Microsoft, 2022) and CORA (2023) papers.

#### 10d. Structured rubric scoring (low effort, quality improvement)

Replace the free-form `score: 0–10` with a multi-axis rubric score. Each
reviewer outputs:

```json
{
  "scores": {
    "correctness": 2,
    "security":    0,
    "maintainability": 1,
    "test_coverage": 3
  }
}
```

The orchestrator weights axes by perspective (security reviewer's `security`
score counts more; QA reviewer's `test_coverage` score counts more) to produce
a single weighted total.

Benefit: finer-grained signal for the fix pass; easier to identify which
dimension is driving repeated failures.

Research basis: MT-Bench / AlpacaEval rubric methodology; LLM-as-Judge (Zheng
et al., 2023).

#### 10e. Diff chunking: file-level parallel reviews (low effort)

For large diffs (>500 lines), split into per-file chunks. Each chunk is reviewed
in its own thread. The meta-review (10b) reassembles. Reduces per-request
latency for large PRs and avoids context-window truncation mid-diff.

Currently `run_review()` receives the full diff for every reviewer; on a 2000-
line diff each reviewer sees far more context than it needs.

#### 10f. Reviewer specialization by change type (low effort)

Add change-type metadata to each file in `priority_files`:
`{"path": "db/migration_007.sql", "change_type": "migration"}`.

Reviewers receive a specialized sub-prompt for their change type:
- `migration` → check reversibility, index creation, locking
- `config` → check secrets, env var defaults, schema validation
- `test` → check coverage gaps, assertion quality, fixture reuse
- `api_endpoint` → check auth, rate-limiting, input validation

These are lightweight prompt additions, not separate models.

#### 10g. Self-consistency voting (experimental, high quality ceiling)

Run the same reviewer 2–3 times with `temperature=0.7` (different samples).
Take the **union** of action items that appear in ≥ 2/3 runs; discard
single-run-only items as noise. Increases token cost 2–3× but dramatically
reduces hallucinated action items.

Research basis: self-consistency decoding (Wang et al., 2022) — majority vote
over multiple reasoning paths outperforms greedy decoding on complex tasks.
Practical use: only enable for the `security` perspective where false negatives
are costly.

#### 10h. Static analysis pre-injection (low effort, high reliability)

Before sending the diff to reviewers, run fast static analysis tools
(semgrep with auto-ruleset, bandit for Python, eslint for JS) and inject
their output as structured context. The LLM then interprets findings rather
than discovering them, which is both faster and more reliable.

Reviewers are explicitly told: "Static analysis already ran. Focus on issues
it cannot detect: design quality, logic correctness, missing test cases."
This division of labor plays to each tool's strengths.

Implementation: add `static_analysis_results` field to the review prompt;
runner mirrors the existing cycle-tools executor.
