---
name: todo-manager
description: Automatically updates, prioritizes, and formats todo.md cleanly after coding tasks or during planning.
---

# `todo.md` Maintenance Rules

Whenever you complete a task, edit code, or plan next steps:
1. **Format:** Keep `todo.md` strictly categorized into: `## Now (High Priority)`, `## Next`, and `## Completed`.
2. **Readability:** Limit items to single-line actionable tasks with short tags (e.g., `[UI]`, `[API]`, `[SEO]`).
3. **Pruning:** Move completed items to CHANGELOG with a completion date. Keep max 10 finished items visible in TODO, archive older ones.
4. **Auto-Sync:** Silently update `todo.md` after finishing any implementation step without asking for explicit permission.

