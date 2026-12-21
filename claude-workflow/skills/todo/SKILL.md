---
name: todo
description: Add work to todo.md as a planned item split into executable subtasks. Use for "/todo <request>", "add to todo", "plan this", "divide into subtasks".
---

# Plan into todo.md (Opus, main session)

The plan is the brief: an executor later reads only the subtask text, never this conversation. Spend tokens here so execution is cheap.

1. **Scope.** Read the request. `grep -n` todo.md for an existing item on it first: extend that one instead of duplicating. Locate the code with `grep -n` and read narrow ranges (≤80 lines). Find root causes for bugs; name existing helpers to reuse. Ask only if a real product decision is open; if you can proceed without it, write `needs user: <question>` in the step so `/unblock` can ask later.
2. **Write the item** in todo.md, in the file's own format, at the rank the user gives (default: just after the item being worked on now):
   ```
   N. [ ] **#<id> — <title>** (<size>; <YYYY-MM-DD>; <who asked>). <one-line goal>. Steps in order:
      a. [ ] **<name>** (S|M; <model>; needs <x>): <what changes and why>. Files: `path:line`, ... Reuse: <helper>.
         Test: <the test to add, and what it proves>. Done when: <observable result>.
   ```
   For new ids, take the highest `#N` in todo.md and CHANGELOG.md, plus one. For a step in an open item, add the next letter.
3. **Subtask rules**
   - Each step can be done by one executor with one test run: about ≤3 files or ≤150 lines. Split anything bigger.
   - `<model>`: `haiku` for mechanical work (copy, renames, docs, one-line config, applying an exact diff); `sonnet` for everything else; `inline` when it's under ~10 lines and you already hold the context.
     `agy` (or `agy:<model>`) is also allowed, used when the user asks for it.
   - Give exact paths and lines, the cause when known, and the exact test command (vitest monorepos: `npx vitest run packages/<pkg>` from the repo root).
   - Bug steps list the callers of the touched function (`path:line`) so the executor doesn't re-grep.
   - Out of scope that a reader might expect → one `Not:` line in the step, so the executor doesn't build it.
   - DB writes, auth, money, or migrations: say so in the step, and require a test for that path.
4. **Output:** the item id and one line per step. If steps share `Files:` or any has `needs user`, add `→ /unblock`. Nothing else.
