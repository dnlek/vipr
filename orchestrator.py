import argparse
import base64
import json
import logging
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

import requests

# ... (existing imports and constants remain unchanged) ...

log = logging.getLogger(__name__)

# Jira Configuration
JIRA_DEFAULT_URL = "https://your-org.atlassian.net"
JIRA_API_VERSION = "3"

def jira_basic_auth(email: str, token: str) -> dict:
    creds = f"{email}:{token}"
    encoded = base64.b64encode(creds.encode()).decode()
    return {"Authorization": f"Basic {encoded}"}

def fetch_jira_tasks(jql: str, url: str, email: str, token: str) -> list[dict]:
    """Fetch tasks from Jira via REST API v3."""
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    params = {"jql": jql, "fields": "summary,description,status,issuetype"}
    all_issues = []
    start_at = 0
    max_results = 50

    while True:
        params["startAt"] = start_at
        params["maxResults"] = max_results
        response = requests.get(
            f"{url}/rest/api/{JIRA_API_VERSION}/search",
            headers=headers,
            params=params,
            auth=(email, token),
        )
        response.raise_for_status()
        data = response.json()

        for issue in data.get("issues", []):
            key = issue["key"]
            fields = issue["fields"]
            all_issues.append({
                "id": key,
                "title": fields.get("summary", ""),
                "description": fields.get("description", ""),
                "_jira_issue_key": key,
                "status": fields.get("status", {}).get("name", ""),
                "type": fields.get("issuetype", {}).get("name", ""),
            })

        total = data.get("total", 0)
        start_at += max_results
        if start_at >= total:
            break

    return all_issues

def post_jira_comment(issue_key: str, url: str, email: str, token: str, body: str) -> None:
    """Post a comment to a Jira issue."""
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    payload = {"body": body}
    response = requests.post(
        f"{url}/rest/api/{JIRA_API_VERSION}/issue/{issue_key}/comment",
        headers=headers,
        json=payload,
        auth=(email, token),
    )
    response.raise_for_status()
    log.info("Posted comment to Jira issue %s", issue_key)

def jira_preflight(url: str, email: str, token: str, jql: str) -> None:
    """Check Jira connectivity, credentials, and JQL results."""
    try:
        # Check auth
        response = requests.get(
            f"{url}/rest/api/{JIRA_API_VERSION}/myself",
            auth=(email, token),
        )
        response.raise_for_status()

        # Check JQL
        tasks = fetch_jira_tasks(jql, url, email, token)
        if not tasks:
            log.warning("JQL query returned no tasks: %s", jql)
        else:
            log.info("Jira preflight OK — %d task(s) found", len(tasks))
    except requests.exceptions.RequestException as e:
        log.error("Jira preflight failed: %s", e)
        sys.exit(1)

# ... (existing functions like gh_run, git_run, etc. remain unchanged) ...

def run_task(task: dict, base_branch: str, pr_base: str | None = None) -> dict:
    sep = "=" * 62
    log.info("\n%s\nTask [%s]: %s\n%s", sep, task["id"], task["title"], sep)
    branch = f"task/{task['id']}"
    create_task_branch(branch, base_branch)

    use_gh = github_configured()
    pr_number: int | None = None
    pr_url = ""
    jira_key = task.get("_jira_issue_key")
    jira_url = os.environ.get("JIRA_URL", JIRA_DEFAULT_URL)
    jira_email = os.environ.get("JIRA_EMAIL", "")
    jira_token = os.environ.get("JIRA_API_TOKEN", "")

    cycles: list[dict] = []
    current_files: list[dict] = []

    for cycle in range(1, MAX_CYCLES + 1):
        log.info("\n--- Cycle %d/%d ---", cycle, MAX_CYCLES)

        if not cycles:
            result = implement(task)
        else:
            pr_context = gh_fetch_pr_comments(pr_number) if use_gh and pr_number else None
            result = apply_fixes(task, current_files, cycles[-1]["reviews"], pr_context=pr_context)

        new_files = result.get("files", [])
        if not new_files:
            log.warning("No files produced in cycle %d — skipping (will retry implement)", cycle)
            continue

        current_files = merge_files(current_files, new_files)

        # ... (existing cycle logic) ...
        
        # Post Jira comment after each cycle if applicable
        if jira_key and jira_email and jira_token:
            summary_text = f"Cycle {cycle} complete. Avg score: {cycles[-1].get('avg_score', 'N/A')}."
            post_jira_comment(jira_key, jira_url, jira_email, jira_token, summary_text)

    # ... (existing finalization logic) ...
    
    # Post final summary to Jira
    if jira_key and jira_email and jira_token and cycles:
        final_score = cycles[-1].get("avg_score", 0)
        status = "good_to_go" if final_score <= THRESHOLD else "needs_work"
        final_comment = f"## Final Summary\n\nTask completed with status: **{status}**.\nFinal Avg Score: **{final_score:.1f}/10.0** (Threshold: {THRESHOLD:.1f}).\n\nCycles completed: {len(cycles)}."
        post_jira_comment(jira_key, jira_url, jira_email, jira_token, final_comment)

    return save_task_summary(task, cycles, status)

# ... (existing main function structure) ...

def main() -> None:
    global MODEL, WORK_DIR, REVIEWS_DIR, MAX_CYCLES, THRESHOLD, PROJECT_CONTEXT, CHECKS_CFG
    global GIT_CMD, GH_CMD, GITHUB_OWNER, GITHUB_REPO, GITHUB_ISSUE_LABELS, GITHUB_ISSUE_STATE
    global EMBED_MODEL, EMBED_BATCH_SIZE

    parser = argparse.ArgumentParser(
        description="Overnight AI coding agent (Ollama/Qwen)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Task sources (in priority order):
  --tasks FILE     load from a JSON file
  --jira-jql JQL   fetch tasks from Jira via JQL
  --jira-issue KEY run a single Jira issue
  (none)           fetch open issues from GitHub via gh CLI

Git/gh aliases:
  --git-cmd git.dnl_key   use a non-standard git binary
  --gh-cmd  gh.dnl        use a non-standard gh binary

Per-project config (.orchestrator.toml in work-dir or tasks-file dir):
  [commands]
  git = "git.dnl_key"
  gh  = "gh.dnl"
  [github]
  owner         = "myorg"
  repo          = "myrepo"
  issue_labels  = ["ai-task"]
  issue_state   = "open"
  [jira]
  url       = "https://your-org.atlassian.net"
  email     = "user@example.com"
  api_token = ""           # from env var JIRA_API_TOKEN if omitted
  jql       = "project = PROJ AND status = 'In Progress'"
  project   = "PROJ"       # for creating issues if needed

Scoring: each reviewer gives 0-10 (0=no issues, 10=critical).
PR approved when mean per-reviewer score <= --threshold (default 3.0). Max mean: 10.0.
Reviewers selected by diff content: code→5 reviewers, config-only→2, docs/empty→1 (generic).
        """,
    )
    # ... (existing args) ...
    
    # Task source
    parser.add_argument(
        "--tasks", default=None,
        help="Path to tasks JSON file. If omitted, issues are fetched from GitHub.",
    )
    parser.add_argument(
        "--jira-jql", default=None,
        help="JQL query to fetch tasks from Jira.",
    )
    parser.add_argument(
        "--jira-issue", default=None,
        help="Run a single Jira issue (e.g. PROJ-123).",
    )
    parser.add_argument(
        "--jira-url", default=None,
        help="Jira instance URL.",
    )
    parser.add_argument(
        "--jira-email", default=None,
        help="Jira email address.",
    )
    parser.add_argument(
        "--jira-token", default=None,
        help="Jira API token.",
    )

    # ... (existing args) ...

    args = parser.parse_args()

    # ... (existing setup) ...
    WORK_DIR = Path(args.work_dir).resolve()
    REVIEWS_DIR = WORK_DIR / "reviews"

    config_search = [WORK_DIR]
    if args.tasks:
        config_search.insert(0, Path(args.tasks).parent.resolve())
    cfg = load_config_file(config_search)

    cmds = cfg.get("commands", {})
    gh_cfg = cfg.get("github", {})
    jira_cfg = cfg.get("jira", {})

    # Jira config resolution
    jira_url = args.jira_url or jira_cfg.get("url", JIRA_DEFAULT_URL)
    jira_email = args.jira_email or jira_cfg.get("email", "")
    jira_token = args.jira_token or os.environ.get("JIRA_API_TOKEN") or jira_cfg.get("api_token", "")
    jira_jql = args.jira_jql or jira_cfg.get("jql", "")
    jira_project = jira_cfg.get("project", "")

    # ... (existing git/gh setup) ...

    # Task fetching
    tasks = []
    using_jira = False

    if args.jira_issue:
        using_jira = True
        tasks = fetch_jira_tasks(f"key = {args.jira_issue}", jira_url, jira_email, jira_token)
        if not tasks:
            log.error("Jira issue %s not found", args.jira_issue)
            sys.exit(1)
    elif args.jira_jql:
        using_jira = True
        jira_preflight(jira_url, jira_email, jira_token, args.jira_jql)
        tasks = fetch_jira_tasks(args.jira_jql, jira_url, jira_email, jira_token)
    elif args.tasks:
        tasks_path = Path(args.tasks)
        if not tasks_path.exists():
            log.error("Tasks file not found: %s", tasks_path)
            sys.exit(1)
        tasks = json.loads(tasks_path.read_text())
        for t in tasks:
            for field in ("id", "title", "description"):
                if field not in t:
                    log.error("Task missing required field '%s': %s", field, t)
                    sys.exit(1)
    else:
        tasks = fetch_github_issues(
            labels=GITHUB_ISSUE_LABELS or None,
            state=GITHUB_ISSUE_STATE,
        )
        if not tasks:
            log.error("No tasks found. Create GitHub issues or pass --tasks <file> or --jira-jql.")
            sys.exit(1)
        tasks.sort(key=lambda t: (
            0 if "bug" in t.get("tags", []) else 1,
            t.get("_github_issue_number", 0),
        ))
        log.info("Task order: %s", [t["id"] for t in tasks])

    # ... (existing project docs/indexing) ...

    # ... (existing task filtering and running) ...
    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]
        log.info("Running %d filtered task(s): %s", len(tasks), args.only)
    else:
        log.info("Running %d task(s)", len(tasks))

    completed_ids: set[str] = set()
    task_queue: list[dict] = list(tasks)
    results = []
    interrupted = False

    while task_queue and not interrupted:
        if completed_ids:
            task_queue = _refresh_task_queue(
                using_github, tasks_path, completed_ids, args.only or None,
            )
            if task_queue:
                log.info(
                    "Task queue refreshed — %d task(s) remaining: %s",
                    len(task_queue), [t["id"] for t in task_queue],
                )
            else:
                log.info("Task queue empty after refresh — done")
                break
            fetch_r = _run(GIT_CMD, ["fetch", "origin", args.base_branch], cwd=WORK_DIR, check=False)
            if fetch_r.returncode == 0:
                log.info("Pulled origin/%s before next task", args.base_branch)

        task = task_queue[0]
        completed_ids.add(task["id"])
        log.info("\nTask %d done so far | next: [%s] %s", len(completed_ids) - 1, task["id"], task["title"])
        try:
            summary = run_task(task, args.base_branch, pr_base)
            results.append(summary)
        except KeyboardInterrupt:
            log.warning("Interrupted — stopping after task %s", task["id"])
            results.append(
                {
                    "task_id": task["id"],
                    "task_title": task["title"],
                    "status": "interrupted",
                    "good_to_go": False,
                    "cycles_completed": 0,
                    "final_score": None,
                    "scores_per_cycle": [],
                },
            )

    # ... (existing post-processing) ...
