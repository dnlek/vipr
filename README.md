<p align="center"><img src="design/logo/vipr-lockup.png" alt="vipr" width="480"></p>

# Vipr

Vipr is the agent harness behind `vipr pilot`: provider clients, a ReAct tool loop, and a retrieval stack (index, vector search, repo map). The issue-to-PR pipeline was removed; `vipr` now has two subcommands, `vipr pilot` and `vipr tool`.

Status: early. The core loop and tool layer are tested (377 tests). Live runs need a local model (default: Ollama) and an authenticated `gh`.

## Demo

`vipr pilot` working through a small todo.md (sped up 1.5×). Independent steps are reviewed in parallel, dependent steps wait for them, a `needs user` step and a deploy step become questions in the hub, and every step ends `[x]`:

![vipr pilot hub run](design/demo/vipr-pilot.gif)

Offline tool calls, run against this repo (no LLM needed):

```console
$ uv run vipr tool search_repo -a query=run_tools --work-dir .
orchestrator/executor.py:  def run_tools(...)

$ uv run vipr tool repo_map --work-dir . | head -5
## Repo Map
(Python files, most referenced by other project files first — use get_lines, get_function, search_file, or get_code for contents)
orchestrator/__init__.py  refs=0.3697 kw=0
orchestrator/config.py  refs=0.04884 kw=0
orchestrator/tools/_constants.py  refs=0.03493 kw=0
```

## Architecture

```
  vipr/cli.py ──► vipr pilot (vipr/pilot/)     vipr tool <name>
                        │                            │
                  agent_loop.py + tools/ (ReAct tool loop, repo_map.py, retrieval)
                        │
                  llm.py / providers/ (ollama, openai, anthropic, google, openrouter)
                        │
       executor.py (git, tests, lint)    config.py (.vipr.toml + ~/.config/vipr/config.toml)
```

## Quick start

Requirements: git. The installer sets up [uv](https://docs.astral.sh/uv/) (and Python 3.11+) for you. Optional: [Ollama](https://ollama.com) (`ollama serve`) for local models and embeddings, the `claude` CLI (detected by `vipr init`, which can then install vipr's Claude Code skills), [gh](https://cli.github.com) logged in (`gh auth login`) for PRs. Unattended runs need `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`; it uses the subscription quota.

```bash
curl -fsSL https://raw.githubusercontent.com/dnlek/vipr/main/install.sh | sh
vipr init
```

Development from a clone:

```bash
git clone https://github.com/dnlek/vipr vipr
cd vipr
uv sync
uv run vipr pilot --help
uv run pytest -q
```

Subcommands: `vipr pilot --help`, `vipr tool --help`.

Known gaps (in code, not just docs):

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
uv run ruff check .               # lint (currently reports existing errors)
```

Layout: `vipr/` is the CLI shim (`vipr.cli:main`); `orchestrator/` holds the logic; `tests/` mirrors it.

## Repository contents

- `vipr/`, `orchestrator/`, `tests/`: the tool. This is the only part packaged by `pyproject.toml`.
- `claude-workflow/`: Claude Code skills, agents, and the `autopilot` loop used to develop this repo. Not part of the Python package. Installed into `~/.claude` with `claude-workflow/install.sh`. See its own README.

## License

MIT. See [LICENSE](LICENSE).
