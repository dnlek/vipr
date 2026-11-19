---
name: audit
description: Audit the repo for SEO (with Search Console data), security, or performance, and plan the fixes into todo.md. Use for "/audit seo|security|perf", "SEO review", "security check", "performance audit".
model: haiku
---

Dispatcher only. Read nothing yourself.

1. Args: `<mode> [extra]`. mode ∈ `seo|security|perf|all`.
   - `seo [path to GSC export dir/CSVs] [analytics CSV]`. No path → look for `Queries.csv`/`Pages.csv` with `ls`; none found → run code checks only.
   - `perf [base URL]`. No URL → inferred only (say so).
   - `all` → one Agent call per mode, all in one message.
2. `Agent(subagent_type: "auditor", prompt: "Repo: <abs path>. Mode: <mode>. Data: <paths|none>. URL: <url|none>. Date: <today>.")`
3. Relay the agent's report unchanged, then: `→ /next runs #<id> a` (or `/next-batch #<id>`).
