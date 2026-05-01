# Viper

LLM-powered autonomous PR agent. Fetches open GitHub issues, plans and implements each one as a branch, runs reviewers, iterates on feedback, and opens a PR — all without human intervention.

## Requirements

- [Ollama](https://ollama.com) running locally (`ollama serve`)
- [gh CLI](https://cli.github.com) authenticated (`gh auth login`)
- Python 3.11+, [uv](https://docs.astral.sh/uv/)

## Installation

```bash
git clone <repo>
cd lopr
uv sync
```

## Quick start

```bash
# Implement all open GitHub issues in the current repo
uv run lopr

# Implement specific tasks from a JSON file
uv run lopr --tasks tasks.json

# Run only a subset of task IDs
uv run lopr --only issue-42 issue-17
```

## Session branch mode (default)

A `lopr/session-<timestamp>` branch is created off the base branch. Each task branch targets the session branch. When a task's review score passes the threshold, it is merged into the session branch automatically. At the end of the run, one PR is opened from the session branch → base branch.

```
main
 └── lopr/session-20260426-103000
       ├── lopr/task-42  (merged into session after review)
       ├── lopr/task-17  (merged into session after review)
       └── lopr/task-8   (merged into session after review)
```

The human reviews a single, cumulative diff. Close the session PR and delete the branch to discard the entire run.

## Isolated mode

```bash
uv run lopr --isolated
```

Each task PR targets the base branch directly. No session branch is created.

## All command-line flags

### Task source

| Flag | Default | Description |
|---|---|---|
| `--tasks FILE` | _(GitHub issues)_ | Load tasks from a JSON file instead of GitHub |
| `--only ID …` | _(all tasks)_ | Run only these task IDs |
| `--issue-labels LABEL …` | _(all labels)_ | Filter GitHub issues by label(s) |
| `--issue-state` | `open` | GitHub issue state to fetch (`open`, `closed`, `all`) |

### Git / GitHub

| Flag | Default | Description |
|---|---|---|
| `--work-dir DIR` | `.` | Working directory (must be a git repo) |
| `--base-branch BRANCH` | `main` | Branch tasks are created from |
| `--pr-base BRANCH` | _(same as `--base-branch`)_ | Branch that PRs target |
| `--isolated` | _(session mode)_ | Each task PR targets base branch directly |
| `--git-cmd CMD` | `git` | git binary or alias |
| `--gh-cmd CMD` | `gh` | gh binary or alias |
| `--github-owner OWNER` | _(auto-detected)_ | GitHub repo owner |
| `--github-repo REPO` | _(auto-detected)_ | GitHub repo name |

### Model

| Flag | Default | Description |
|---|---|---|
| `--model MODEL` | `qwen3.6:35b-a3b-q8_0` | Ollama model for implement / review phases |
| `--plan-model MODEL` | _(same as `--model`)_ | Ollama model for the planning pass |
| `--embed-model MODEL` | _(same as `--model`)_ | Ollama model for embeddings |

### Review / scoring

| Flag | Default | Description |
|---|---|---|
| `--threshold FLOAT` | `3.0` | Mean per-reviewer score for auto-approval (0–10, lower = stricter) |
| `--max-cycles INT` | `3` | Max implement → review → fix cycles per task |

### Feature toggles

| Flag | Description |
|---|---|
| `--no-check` | Skip Ollama connectivity check at startup |
| `--no-tools` | Skip cycle tool execution (linter / test runs) |
| `--no-detect` | Skip project stack auto-detection |
| `--no-plan` | Skip the planning pass before implementation |
| `--no-index` | Skip semantic project index (use BM25 + full doc context) |
| `--no-agent-tools` | Disable ReAct file-read/search tool loop (on by default) |
| `--agent-max-rounds INT` | Max tool-use rounds per phase (default: 8) |
| `--allow-run-command` | Allow LLM to run arbitrary shell commands via `run_command` tool |

## Per-project config (`.vipr.toml`)

Place in the work directory (or alongside `--tasks`). CLI flags override file values.

```toml
[commands]
git = "git"
gh  = "gh"

[github]
owner        = "myorg"
repo         = "myrepo"
issue_labels = ["ai-task"]
issue_state  = "open"
pr_base      = "main"

[models]
plan    = "qwen3:32b"   # planning pass
# implement and review use the --model flag

[agent]
tools_enabled     = false
max_rounds        = 8
allow_run_command = false

[cycle]
# Commands run after each implement cycle; failures are fed back to the LLM.
# Supports {work_dir}, {branch}, {task_id} substitutions.
# When omitted, commands are auto-detected from the project stack.
tools = [
  { name = "test", command = "uv run pytest --tb=short -q", timeout = 120 },
  { name = "lint", command = "uv run ruff check .",         timeout = 30  },
]
```

### Scoring

Each reviewer scores the diff 0–10 (0 = no issues, 10 = critical). The PR is auto-approved when the mean per-reviewer score is ≤ `--threshold`. Six reviewer perspectives run in parallel: security, architecture, code quality, QA, API design, and generic.

### Project auto-detection

On startup, lopr scans the work directory and immediate subdirectories to detect:

- **Python** — uv, poetry, pipenv, or pip; pytest or unittest; ruff, flake8, pylint, or mypy
- **Node.js** — pnpm, yarn, bun, or npm; reads `package.json` scripts
- **Arduino / ESP32** — PlatformIO (`pio`), ESP-IDF (`idf.py`), or plain `arduino-cli`
- **Makefile** — parses targets; merges run/build into other detected stacks

Monorepo support: each subdirectory is scanned independently. Root-level stacks are dropped when the same type is found in a subdirectory.

Detected test and lint commands are added to `CYCLE_TOOLS` automatically. Explicit `[cycle] tools` in `.vipr.toml` override detected ones with the same name. Use `--no-detect` to disable.

## Development

### Running tests

```bash
uv run pytest
```

To run a specific test file:

```bash
uv run pytest tests/test_autodetect.py -v
```

### Running the linter

```bash
uv run ruff check .
```

To auto-fix lint issues:

```bash
uv run ruff check --fix .
```

### Project structure

```
orchestrator/
  __main__.py     — CLI entry point, implement/fix/review orchestration
  autodetect.py   — project stack auto-detection (Python, Node, Arduino, Makefile)
  agent_loop.py   — ReAct tool-use loop
  config.py       — mutable globals set at startup
  editor.py       — search/replace edit application with fuzzy/LLM fallback
  executor.py     — git operations, cycle tool execution
  github.py       — gh CLI wrappers, PR/comment management
  llm.py          — Ollama HTTP client
  planner.py      — pre-implementation planning pass
  repo_map.py     — AST-based repo map for LLM context
  reviewer.py     — multi-perspective code review
  tools.py        — agent tool handlers (get_code, search_repo, run_tests, …)

tests/
  test_autodetect.py   — 44 tests
  test_editor.py       — 13 tests
  test_planner.py      — 15 tests
  test_tools.py        — 32 tests
```
