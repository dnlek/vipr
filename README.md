# Vipr

Vipr takes GitHub issues (or a JSON task list), has a local LLM plan and implement each one on its own branch, runs review perspectives over the diff, and opens a pull request per task.

Status: early. The core loop and tool layer are tested (211 tests). Live runs need a local model (default: Ollama) and an authenticated `gh`.

## Demo

Offline tool calls, run against this repo (no LLM needed):

```console
$ uv run vipr tool search_repo -a query=find_open_vipr_prs --work-dir .
orchestrator/__main__.py:35:    find_open_vipr_prs,
orchestrator/__main__.py:1250:    open_prs = find_open_vipr_prs()
orchestrator/github.py:198:def find_open_vipr_prs() -> list[dict]:

$ uv run vipr tool repo_map --work-dir . | head -5
## Repo Map
(Python files, most referenced by other project files first — use get_lines, get_function, search_file, or get_code for contents)
orchestrator/__init__.py  refs=32 kw=0
orchestrator/config.py  refs=30 kw=0
orchestrator/tools/_constants.py  refs=10 kw=0
```

A full implement run (`uv run vipr --tasks tasks.json`) is not captured here.

## Architecture

```
            GitHub issues / --tasks FILE
                        │
                        ▼
  vipr/cli.py ──► orchestrator/__main__.py  (run loop, per task)
                        │
       ┌────────────────┼──────────────────────────────┐
       ▼                ▼                              ▼
  planner.py     agent_loop.py + tools/          reviewer.py
  (plan pass)    (ReAct tool loop, editor.py     (review perspectives
                  search/replace, repo_map.py)    score the diff)
       │                │                              │
       └──────► llm.py / providers/ ◄─────────────────┘
                 (ollama, openai, anthropic, google)
                        │
       executor.py (git, cycle tools: tests, lint)
       github.py   (gh: branch push, PR create/comment)
       config.py   (CLI flags + ~/.config/vipr/config.toml + .vipr.toml)
```

## Quick start

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), a running [Ollama](https://ollama.com) (`ollama serve`) for the default provider, and [gh](https://cli.github.com) logged in (`gh auth login`) if you want PRs.

```bash
git clone <this-repo-url> vipr
cd vipr
uv sync
uv run vipr --help
uv run pytest -q
```

Run on your own project:

```bash
cd /path/to/your/project
uv run --project /path/to/vipr vipr                 # open GitHub issues
uv run --project /path/to/vipr vipr --tasks tasks.json
uv run --project /path/to/vipr vipr --only issue-42 issue-17
```

Full flag list: `vipr --help`.

## What a run does

- Each task gets a branch `task/<id>` cut from `--base-branch`.
- The model plans, implements, and runs cycle tools (tests/lint, auto-detected or set in `.vipr.toml`).
- Review perspectives score the diff; failures feed back into the next cycle.
- One PR per task is created or reused against `--pr-base` (defaults to `--base-branch`).
- On startup, open `task/*` PRs from earlier runs are listed and you are asked what to do with them.

Known gaps (in code, not just docs):

- `--isolated` is parsed but has no effect. There is no session branch; every run is per-task PRs as above.
- Lint is not part of CI yet: ruff is a dev dependency but `ruff check .` reports existing errors.

## Configuration

Precedence: CLI flags > `.vipr.toml` in the work dir > `~/.config/vipr/config.toml`.

```toml
# .vipr.toml
[models]
plan = "qwen3:32b"          # planning pass; implement/review use --model

[agent]
tools_enabled     = false
max_rounds        = 8
allow_run_command = false

[cycle]
# Commands after each implement cycle; failures go back to the LLM.
# Placeholders: {work_dir}, {branch}, {task_id}. Omit to auto-detect.
tools = [
  { name = "test", command = "uv run pytest --tb=short -q", timeout = 120 },
  { name = "lint", command = "uv run ruff check .",         timeout = 30  },
]
```

Provider keys live under `[llm.api_keys]` for openai, anthropic, or google. Default provider is `ollama`, default model is `qwen3.6:35b-a3b-q8_0`.

## Development

```bash
uv run pytest -q                  # Python tests
bash claude-workflow/skills/autopilot/test/*.test.sh   # shell tests for claude-workflow (see below)
uv run ruff check .               # lint (currently reports existing errors)
```

Layout: `vipr/` is the CLI shim (`vipr.cli:main`); `orchestrator/` holds the logic; `tests/` mirrors it.

## Repository contents

- `vipr/`, `orchestrator/`, `tests/`: the tool. This is the only part packaged by `pyproject.toml`.
- `claude-workflow/`: Claude Code skills, agents, and the `autopilot` loop used to develop this repo. Not part of the Python package. Installed into `~/.claude` with `claude-workflow/install.sh`. See its own README.

## License

MIT. See [LICENSE](LICENSE).
