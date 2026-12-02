# Vipr

Vipr takes GitHub issues (or a JSON task list), has a local LLM plan and implement each one on its own branch, runs review perspectives over the diff, and opens a pull request per task.

Status: early. The core loop and tool layer are tested (377 tests). Live runs need a local model (default: Ollama) and an authenticated `gh`.

## Demo

Offline tool calls, run against this repo (no LLM needed):

```console
$ uv run vipr tool search_repo -a query=find_open_vipr_prs --work-dir .
orchestrator/github.py:204:def find_open_vipr_prs() -> list[dict]:
orchestrator/pr_resume.py:10:    find_open_vipr_prs,
orchestrator/pr_resume.py:140:    open_prs = find_open_vipr_prs()

$ uv run vipr tool repo_map --work-dir . | head -5
## Repo Map
(Python files, most referenced by other project files first — use get_lines, get_function, search_file, or get_code for contents)
orchestrator/__init__.py  refs=0.3697 kw=0
orchestrator/config.py  refs=0.04884 kw=0
orchestrator/tools/_constants.py  refs=0.03493 kw=0
```

A full implement run (`uv run vipr --tasks tasks.json`) is not captured here.

## Architecture

```
            GitHub issues / --tasks FILE
                        │
                        ▼
  vipr/cli.py ──► orchestrator/__main__.py  (run loop) ──► pipeline.py (run_task, per task)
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

- No session-branch mode: every run is per-task PRs as above.
- Lint is not part of CI yet: ruff is a dev dependency but `ruff check .` reports existing errors.

## Configuration

Precedence: CLI flags > `.vipr.toml` in the work dir > `~/.config/vipr/config.toml`.

Per-phase models: set `[llm.roles.<phase>] model = "..."` (`plan`, `implement`, `review`); `[models] plan|implement|review` is an alias, and `[llm.roles]` wins when both are set.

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

Review options (`[review]`):

- `plan_enabled` — run the review planning pass before implementation (default `true`); `--no-review-plan` skips it for one run.
- `triage_model` — model for the diff pre-screen that runs before review perspectives (default unset, so triage is off).
- `synthesize` — when `true`, merge the raw reviews into one ranked list (default `false`).
- `static` — list of static analysers (e.g. `["ruff"]`) run on the changed files; their output goes into the review prompt (default `[]`).
- `precedents` — when `true`, store each review's action items in `.vipr/files.db` and show reviewers similar past findings (default `false`).
- `security_votes` — run the `security` reviewer N times and keep only items most runs agree on (default `1`, off).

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
