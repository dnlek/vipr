# lopr

LLM-powered PR reviewer.

## Usage

```bash
lopr --base-branch main --isolated
```

## Flags

- `--base-branch`: Target branch for PRs (default: `main`).
- `--isolated`: Run in isolated mode. Each task PR targets the base branch directly with no session branch and no auto-merge. (Default: session branch mode)

## Session Branch Mode

By default, `lopr` uses a session branch mode. A single `lopr/session-<timestamp>` branch is created off the base branch at the start of each run. All task branches target the session branch instead of the base branch. After each task's review cycle passes the threshold, the tool merges that task branch into the session branch automatically. At the end of the run, one PR is opened from the session branch → base branch for human review.

```
main
 └── lopr/session-20260426-103000
       ├── lopr/task-42  (merged into session after review)
       ├── lopr/task-17  (merged into session after review)
       └── lopr/task-8   (merged into session after review)
```

The human reviews a single, cumulative diff. The entire session can be discarded by closing the session PR and deleting the branch.

## Isolated Mode

Use `--isolated` to preserve the previous behavior where each task PR targets the base branch directly.
