---
name: commit
description: Stage verified changes and write concise conventional commit messages using Haiku.
model: haiku
---

# Efficient Commit Directive

1. **Pre-Commit Check:** Run type checks or build scripts via `Bash` before staging.
2. **Atomic Staging:** Run `git status` and stage only files related to the specific completed task.
3. **Format Enforcement:**
   - Format: `<type>(<scope>): <short imperative summary>`
   - Types: `feat`, `fix`, `refactor`, `perf`, `test`, `chore`, `docs`.
   - Keep header under 50 chars, lower-case, no trailing period.
4. **Execution:** Execute `git commit -m "<message>"`.
5. **No Fluff Output:**
   - Output ONLY: `✓ Committed [hash]: <type>(<scope>): <summary>`

