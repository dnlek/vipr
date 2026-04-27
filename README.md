# lopr

AI-powered PR review orchestrator.

## Setup

```bash
uv sync
```

## Running

```bash
uv run lopr [options]
```

### Options

| Flag | Default | Description |
|---|---|---|
| `--work-dir DIR` | `.` | Working directory |
| `--tasks PATH` | auto | Path to tasks file |
| `--threshold FLOAT` | 3.0 | Mean per-reviewer score for auto-approval (lower = stricter, max 10.0) |
| `--max-cycles INT` | 3 | Max review+fix cycles per task |
| `--only ID [ID ...]` | all | Run only specific task IDs |
| `--no-check` | — | Skip Ollama connectivity check |
| `--no-index` | — | Skip semantic project index (use BM25 + full doc context) |
| `--embed-model MODEL` | default | Ollama embedding model |
| `--git-cmd CMD` | `git` | git binary/alias (e.g. `git.dnl_key`) |
| `--gh-cmd CMD` | `gh` | gh binary/alias (e.g. `gh.dnl`) |
| `--github-owner OWNER` | auto | GitHub repo owner (auto-detected from remote) |
| `--github-repo REPO` | auto | GitHub repo name (auto-detected from remote) |
| `--issue-labels LABEL [...]` | — | Filter GitHub issues by label(s) |
| `--issue-state STATE` | `open` | GitHub issue state: `open`, `closed`, or `all` |

### Example

```bash
uv run lopr --work-dir /path/to/repo --max-cycles 5 --threshold 8.0
```

GitHub owner/repo can be set in `.orchestrator.toml` instead of CLI flags:

```toml
[github]
owner = "my-org"
repo = "my-repo"
```

## Tests

```bash
uv sync
uv run pytest
```

## Dev tools

```bash
uv run ruff check .
uv run ruff format .
```
