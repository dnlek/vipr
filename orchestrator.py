#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "requests>=2.31.0",
# ]
# ///
"""
Overnight AI coding agent using Ollama/Qwen.

Reads a task list, implements each task, creates a git branch, runs multi-perspective
code reviews with scored feedback, iterates up to --max-cycles times, and marks PRs
as approved when the cumulative review score falls at or below --threshold.

Scoring: 0 = no issues, 10 = critical/many issues (lower total = better code).

Usage:
    uv run orchestrator.py --tasks tasks.json --work-dir /path/to/project
    uv run orchestrator.py --tasks tasks.json --only task-001 task-003
"""

import argparse
import json
import logging
import re
import subprocess
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    import requests
except ImportError:
    sys.exit("Dependency missing — run via:  uv run orchestrator.py")

# ── Defaults ──────────────────────────────────────────────────────────────────

OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 15  # total review score ≤ this → approved (lower = better)

PERSPECTIVES: list[dict[str, str]] = [
    {
        "name": "security",
        "role": "Security Engineer",
        "focus": (
            "vulnerabilities, authentication/authorization flaws, injection risks, "
            "OWASP Top 10, secrets exposure, insecure deserialization, SSRF"
        ),
    },
    {
        "name": "architecture",
        "role": "Software Architect",
        "focus": (
            "SOLID principles, coupling/cohesion, design patterns, separation of concerns, "
            "scalability, extensibility, dependency management"
        ),
    },
    {
        "name": "code_quality",
        "role": "Senior Developer",
        "focus": (
            "code smells, naming clarity, cyclomatic complexity, duplication, "
            "readability, dead code, over-engineering"
        ),
    },
    {
        "name": "qa",
        "role": "QA Engineer",
        "focus": (
            "test coverage, edge cases, error handling, input validation, "
            "test quality, missing assertions, flakiness risks"
        ),
    },
    {
        "name": "design",
        "role": "API/UX Designer",
        "focus": (
            "API ergonomics, interface clarity, consistency, developer experience, "
            "documentation completeness, backward compatibility"
        ),
    },
]

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("agent.log"),
    ],
)
log = logging.getLogger(__name__)

# ── Module-level globals (reassigned by main() before any calls) ──────────────

MODEL = DEFAULT_MODEL
WORK_DIR = Path()
REVIEWS_DIR = Path("reviews")
MAX_CYCLES = DEFAULT_MAX_CYCLES
THRESHOLD = DEFAULT_THRESHOLD
PROJECT_CONTEXT = ""  # loaded from ARCHITECTURE.md and other docs in tasks dir / work dir

# Git / GitHub globals
GIT_CMD = "git"
GH_CMD = "gh"
GITHUB_OWNER = ""
GITHUB_REPO = ""
GITHUB_ISSUE_LABELS: list[str] = []
GITHUB_ISSUE_STATE = "open"


# ── Project documentation loader ──────────────────────────────────────────────

DOC_FILES = ["ARCHITECTURE.md", "MANIFESTO.md", "CONTRIBUTING.md", "DECISIONS.md"]


def load_project_docs(tasks_path: Path, work_dir: Path) -> str:
    """Read architecture and design docs, injected into every agent prompt."""
    docs = []
    seen: set[Path] = set()
    for search_dir in [tasks_path.parent.resolve(), work_dir]:
        for name in DOC_FILES:
            p = (search_dir / name).resolve()
            if p not in seen and p.exists():
                seen.add(p)
                docs.append(f"=== {name} ===\n{p.read_text()}")
                log.info("Loaded project doc: %s", p)
    if not docs:
        log.info("No project docs found (ARCHITECTURE.md etc.) — proceeding without context")
    return "\n\n".join(docs)


# ── Project config file (.orchestrator.toml) ──────────────────────────────────

CONFIG_FILE_NAMES = [".orchestrator.toml", "orchestrator.toml"]


def load_config_file(search_dirs: list[Path]) -> dict:
    """Load the first .orchestrator.toml found, searching dirs in order."""
    for d in search_dirs:
        for name in CONFIG_FILE_NAMES:
            p = d / name
            if p.exists():
                log.info("Loading project config: %s", p)
                with p.open("rb") as f:
                    return tomllib.load(f)
    return {}


# ── GitHub / gh CLI helpers ───────────────────────────────────────────────────

def gh_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run a gh CLI command (uses the configured GH_CMD alias)."""
    result = subprocess.run([GH_CMD, *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode, [GH_CMD, *args], result.stdout, result.stderr
        )
    return result


def detect_github_remote() -> tuple[str, str]:
    """Parse owner and repo from the git remote origin URL. Returns ('', '') on failure."""
    result = subprocess.run(
        [GIT_CMD, "remote", "get-url", "origin"],
        cwd=WORK_DIR, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return "", ""
    url = result.stdout.strip()
    # Handles: git@github.com:owner/repo.git  and  https://github.com/owner/repo.git
    m = re.search(r"[:/]([^/:]+)/([^/\s]+?)(?:\.git)?$", url)
    if m:
        return m.group(1), m.group(2)
    return "", ""


def run_preflight_checks(need_gh: bool) -> None:
    """Verify git cmd, gh cmd+auth, and remote state before touching the repo."""
    errors: list[str] = []
    warnings: list[str] = []

    # ── git ──
    r = subprocess.run([GIT_CMD, "--version"], capture_output=True, text=True)
    if r.returncode != 0:
        errors.append(
            f"git command not found: '{GIT_CMD}'. "
            "Set --git-cmd or [commands] git in .orchestrator.toml"
        )
    else:
        log.info("git OK: %s", r.stdout.strip())

    # ── gh ──
    if need_gh:
        r = subprocess.run([GH_CMD, "--version"], capture_output=True, text=True)
        if r.returncode != 0:
            errors.append(
                f"gh command not found: '{GH_CMD}'. "
                "Install from cli.github.com or set --gh-cmd / [commands] gh in .orchestrator.toml"
            )
        else:
            log.info("gh OK: %s", r.stdout.splitlines()[0].strip())

        r = subprocess.run([GH_CMD, "auth", "status"], capture_output=True, text=True)
        if r.returncode != 0:
            errors.append(
                f"gh is not authenticated (run: {GH_CMD} auth login).\n"
                f"  {r.stderr.strip()}"
            )
        else:
            log.info("gh auth: OK")

    # ── remote origin ──
    r = subprocess.run(
        [GIT_CMD, "remote", "get-url", "origin"],
        cwd=WORK_DIR, capture_output=True, text=True,
    )
    if r.returncode != 0:
        warnings.append(
            "No 'origin' remote configured. Branches stay local. "
            f"Add one with: {GIT_CMD} remote add origin <url>"
        )
    else:
        log.info("origin: %s", r.stdout.strip())

    # ── working tree ──
    r = subprocess.run(
        [GIT_CMD, "status", "--porcelain"],
        cwd=WORK_DIR, capture_output=True, text=True,
    )
    if r.stdout.strip():
        warnings.append("Working tree has uncommitted changes — agent commits may include them")

    for w in warnings:
        log.warning("Pre-flight: %s", w)
    if errors:
        for e in errors:
            log.error("Pre-flight FAILED: %s", e)
        raise RuntimeError(f"{len(errors)} pre-flight check(s) failed — see above")


def fetch_github_issues(
    labels: list[str] | None = None,
    state: str = "open",
) -> list[dict]:
    """Fetch GitHub issues via gh CLI and convert to orchestrator task dicts."""
    args = [
        "issue", "list",
        "--json", "number,title,body,labels",
        "--state", state,
        "--limit", "100",
    ]
    if GITHUB_OWNER and GITHUB_REPO:
        args += ["--repo", f"{GITHUB_OWNER}/{GITHUB_REPO}"]
    if labels:
        for label in labels:
            args += ["--label", label]

    log.info(
        "Fetching GitHub issues (repo=%s/%s state=%s labels=%s)...",
        GITHUB_OWNER or "auto", GITHUB_REPO or "auto", state, labels or [],
    )
    result = gh_run(args)
    issues = json.loads(result.stdout)

    if not issues:
        log.warning("No issues found — check state/labels filters")
        return []

    tasks = []
    for issue in issues:
        body = (issue.get("body") or "").strip()
        tasks.append({
            "id": f"issue-{issue['number']}",
            "title": issue["title"],
            "description": body or f"Implement: {issue['title']}",
            "tags": [lb["name"] for lb in issue.get("labels", [])],
            "files": [],
            "_github_issue_number": issue["number"],
        })
        log.info("  #%d: %s", issue["number"], issue["title"])

    log.info("Fetched %d issue(s) as tasks", len(tasks))
    return tasks


# ── Ollama ────────────────────────────────────────────────────────────────────

def ollama_chat(messages: list[dict], temperature: float = 0.2) -> str:
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": MODEL,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_ctx": 32768,
                "num_predict": 8192,
            },
        },
        timeout=900,  # 15-minute cap; large models can be slow
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def check_ollama() -> bool:
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        available = [m["name"] for m in r.json().get("models", [])]
        if MODEL not in available:
            log.warning(
                "Model '%s' not in Ollama — will be pulled on first use. Available: %s",
                MODEL,
                available,
            )
    except Exception:
        log.exception("Cannot reach Ollama at %s", OLLAMA_URL)
        return False
    else:
        return True


# ── JSON extraction ───────────────────────────────────────────────────────────

def extract_json(text: str) -> Any:
    # Strip Qwen3 chain-of-thought blocks before parsing
    text = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
    for pattern in [
        r"```(?:json)?\s*([\s\S]*?)```",
        r"(\{[\s\S]*\})",
        r"(\[[\s\S]*\])",
    ]:
        m = re.search(pattern, text)
        if m:
            try:
                return json.loads(m.group(1).strip())
            except json.JSONDecodeError:
                continue
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


# ── Git helpers ───────────────────────────────────────────────────────────────

def git_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [GIT_CMD, *args], cwd=WORK_DIR, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode, args, result.stdout, result.stderr
        )
    return result


def ensure_git_repo() -> None:
    if (WORK_DIR / ".git").exists():
        return
    log.info("Initializing git repo in %s", WORK_DIR)
    # Modern git supports -b; fall back for older versions
    r = subprocess.run(
        [GIT_CMD, "init", "-b", "main"], cwd=WORK_DIR, capture_output=True
    )
    if r.returncode != 0:
        subprocess.run([GIT_CMD, "init"], cwd=WORK_DIR, capture_output=True)
    # Set local identity so commits work even without global git config
    for key, val in [
        ("user.email", "agent@overnight.local"),
        ("user.name", "Overnight Agent"),
    ]:
        existing = subprocess.run(
            [GIT_CMD, "config", key], cwd=WORK_DIR, capture_output=True
        )
        if not existing.stdout.strip():
            subprocess.run([GIT_CMD, "config", "--local", key, val], cwd=WORK_DIR)
    git_run(["commit", "--allow-empty", "-m", "chore: initial commit"])


def create_task_branch(branch: str, base: str) -> None:
    git_run(["checkout", base])
    result = git_run(["checkout", "-b", branch], check=False)
    if result.returncode != 0:
        git_run(["checkout", branch])  # branch already exists — reuse it
    log.info("Branch: %s", branch)


def commit_all(message: str) -> str | None:
    if not git_run(["status", "--porcelain"]).stdout.strip():
        return None
    git_run(["add", "-A"])
    git_run(["commit", "-m", message])
    return git_run(["rev-parse", "HEAD"]).stdout.strip()


def get_diff(base: str) -> str:
    result = git_run(["diff", f"{base}...HEAD"], check=False)
    return result.stdout or "(empty diff)"


# ── File I/O ──────────────────────────────────────────────────────────────────

def write_files(files: list[dict]) -> None:
    for f in files:
        path = WORK_DIR / f["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f["content"], encoding="utf-8")
        log.info("  wrote %s (%d chars)", f["path"], len(f["content"]))


def merge_files(base: list[dict], updates: list[dict]) -> list[dict]:
    """Overlay updated files onto base list, matched by path."""
    index = {f["path"]: f for f in base}
    for f in updates:
        index[f["path"]] = f
    return list(index.values())


# ── Prompt templates ──────────────────────────────────────────────────────────

IMPL_SYSTEM = """\
You are an expert software engineer. Implement the task completely and correctly.
Return ONLY a valid JSON object — no prose, no markdown outside the JSON:
{
  "files": [
    {"path": "relative/path/from/project/root.ext", "content": "<full file content>"}
  ],
  "summary": "one-line description of what was implemented",
  "notes": "important decisions, trade-offs, or assumptions"
}"""

FIX_SYSTEM = """\
You are an expert software engineer addressing code review feedback.
Return ONLY a valid JSON object:
{
  "files": [
    {"path": "relative/path", "content": "<complete updated file content>"}
  ],
  "summary": "one-line description of what changed",
  "addressed": ["review issue addressed 1", "..."],
  "deferred": ["issue deferred — reason why"]
}"""

REVIEW_SYSTEM = """\
You are a {role} conducting a pull request review.
Return ONLY a valid JSON object:
{{
  "perspective": "{name}",
  "score": <integer 0-10; 0 = no issues found, 10 = critical or many issues>,
  "issues": ["specific, concrete issue 1", "..."],
  "suggestions": ["actionable fix or improvement 1", "..."],
  "verdict": "approve" or "request_changes",
  "summary": "one sentence summarizing your review"
}}
Be specific and honest. Score 0 if you genuinely find nothing wrong in your area."""


# ── Agent calls ───────────────────────────────────────────────────────────────

def implement(task: dict) -> dict:
    log.info("Implementing: %s", task["title"])
    context_blocks = ""
    for fp in task.get("files", []):
        p = WORK_DIR / fp
        if p.exists():
            context_blocks += f"\n\n--- {fp} (existing) ---\n{p.read_text()}"

    user_msg = f"Task: {task['title']}\n\n{task['description']}"
    if context_blocks:
        user_msg += f"\n\nExisting files for context:{context_blocks}"
    if PROJECT_CONTEXT:
        user_msg = (
            f"PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully and follow strictly):\n"
            f"{PROJECT_CONTEXT}\n\n{'─'*60}\n\n{user_msg}"
        )

    raw = ollama_chat(
        [
            {"role": "system", "content": IMPL_SYSTEM},
            {"role": "user", "content": user_msg},
        ]
    )
    result = extract_json(raw)
    if not result or "files" not in result:
        log.warning("Implementation response did not contain parseable JSON — no files generated")
        return {"files": [], "summary": "parse error", "notes": raw[:1000]}
    return result


def apply_fixes(task: dict, current_files: list[dict], reviews: list[dict]) -> dict:
    log.info("Applying fixes from review feedback")
    files_text = "\n\n".join(f"--- {f['path']} ---\n{f['content']}" for f in current_files)
    review_text = ""
    for r in reviews:
        if r.get("verdict") == "approve":
            continue
        review_text += (
            f"\n## {r.get('role', r.get('perspective'))} (score {r.get('score')}/10)\n"
        )
        for issue in r.get("issues", []):
            review_text += f"  Issue: {issue}\n"
        for sug in r.get("suggestions", []):
            review_text += f"  Suggestion: {sug}\n"

    if not review_text.strip():
        review_text = "(all reviewers approved — no changes needed)"

    sep = "─" * 60
    arch_prefix = (
        f"PROJECT ARCHITECTURE AND CONSTRAINTS (follow strictly):\n{PROJECT_CONTEXT}\n\n{sep}\n\n"
        if PROJECT_CONTEXT
        else ""
    )
    raw = ollama_chat(
        [
            {"role": "system", "content": FIX_SYSTEM},
            {"role": "user", "content": (
                f"{arch_prefix}"
                f"Task: {task['title']}\n\n"
                f"Current implementation:\n{files_text}\n\n"
                f"Review feedback to address:\n{review_text}\n\n"
                "Return the complete updated files."
            )},
        ],
        temperature=0.15,
    )
    result = extract_json(raw)
    if not result or "files" not in result:
        log.warning("Fix response did not parse — returning unchanged files")
        return {"files": current_files, "summary": "parse error"}
    return result


def run_review(diff: str, task: dict, perspective: dict, cycle: int) -> dict:
    system = REVIEW_SYSTEM.format(role=perspective["role"], name=perspective["name"])
    sep = "─" * 60
    arch_note = (
        f"PROJECT ARCHITECTURE (verify the diff conforms to this):\n{PROJECT_CONTEXT}\n\n{sep}\n\n"
        if PROJECT_CONTEXT
        else ""
    )
    raw = ollama_chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": (
                f"{arch_note}"
                f"You are reviewing as: {perspective['role']}\n"
                f"Your focus area: {perspective['focus']}\n\n"
                f"Task being implemented: {task['title']}\n"
                f"{task.get('description', '')}\n\n"
                f"Full diff (cycle {cycle}):\n{diff[:14000]}"
            )},
        ],
        temperature=0.3,
    )
    result = extract_json(raw)
    if not result:
        log.warning("Review parse failed for %s", perspective["name"])
        result = {
            "perspective": perspective["name"],
            "score": 5,
            "issues": ["response could not be parsed"],
            "suggestions": [],
            "verdict": "request_changes",
            "summary": "parse error",
        }
    result["role"] = perspective["role"]
    return result


def run_all_reviews(diff: str, task: dict, cycle: int) -> list[dict]:
    reviews = []
    for p in PERSPECTIVES:
        r = run_review(diff, task, p, cycle)
        log.info("  [%s] score=%s/10  verdict=%s", p["name"], r.get("score"), r.get("verdict"))
        reviews.append(r)
    return reviews


# ── Persistence ───────────────────────────────────────────────────────────────

def save_cycle(task_id: str, cycle: int, impl: dict, reviews: list[dict]) -> int:
    out = REVIEWS_DIR / task_id / f"cycle-{cycle}"
    out.mkdir(parents=True, exist_ok=True)

    (out / "implementation.json").write_text(
        json.dumps(
            {
                "summary": impl.get("summary"),
                "notes": impl.get("notes"),
                "files_written": [f["path"] for f in impl.get("files", [])],
            },
            indent=2,
        )
    )
    for r in reviews:
        (out / f"review_{r.get('perspective', 'unknown')}.json").write_text(
            json.dumps(r, indent=2)
        )

    total = sum(r.get("score", 0) for r in reviews)
    approvals = sum(1 for r in reviews if r.get("verdict") == "approve")
    (out / "summary.json").write_text(
        json.dumps(
            {
                "cycle": cycle,
                "timestamp": datetime.now(UTC).isoformat(),
                "total_score": total,
                "max_possible": len(reviews) * 10,
                "approvals": f"{approvals}/{len(reviews)}",
                "scores": {r.get("perspective"): r.get("score") for r in reviews},
                "verdicts": {r.get("perspective"): r.get("verdict") for r in reviews},
            },
            indent=2,
        )
    )
    log.info(
        "  Cycle %d → total score %d/%d | %d/%d approvals",
        cycle,
        total,
        len(reviews) * 10,
        approvals,
        len(reviews),
    )
    return total


def save_task_summary(task: dict, cycles: list[dict], status: str) -> dict:
    out = REVIEWS_DIR / task["id"]
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "task_id": task["id"],
        "task_title": task["title"],
        "status": status,
        "good_to_go": status == "good_to_go",
        "completed_at": datetime.now(UTC).isoformat(),
        "cycles_completed": len(cycles),
        "scores_per_cycle": [c["total_score"] for c in cycles],
        "final_score": cycles[-1]["total_score"] if cycles else None,
        "threshold": THRESHOLD,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    log.info("Task %s → %s", task["id"], status)
    return summary


# ── Task orchestration ────────────────────────────────────────────────────────

def run_task(task: dict, base_branch: str) -> dict:
    sep = "=" * 62
    log.info("\n%s\nTask [%s]: %s\n%s", sep, task["id"], task["title"], sep)
    branch = f"task/{task['id']}"
    create_task_branch(branch, base_branch)

    cycles: list[dict] = []
    current_files: list[dict] = []

    for cycle in range(1, MAX_CYCLES + 1):
        log.info("\n--- Cycle %d/%d ---", cycle, MAX_CYCLES)

        if cycle == 1:
            result = implement(task)
        else:
            result = apply_fixes(task, current_files, cycles[-1]["reviews"])

        new_files = result.get("files", [])
        if not new_files:
            log.warning("No files produced in cycle %d — skipping", cycle)
            continue

        current_files = merge_files(current_files, new_files)
        write_files(new_files)

        sha = commit_all(f"[{task['id']}] cycle {cycle}: {result.get('summary', 'update')}")
        if sha is None and cycle > 1:
            log.info("No file changes detected — stopping early")
            break

        diff = get_diff(base_branch)
        log.info("Running code reviews...")
        reviews = run_all_reviews(diff, task, cycle)

        total_score = save_cycle(task["id"], cycle, result, reviews)
        cycles.append(
            {"cycle": cycle, "total_score": total_score, "reviews": reviews, "sha": sha},
        )

        if total_score <= THRESHOLD:
            log.info("Score %d <= threshold %d — PR APPROVED", total_score, THRESHOLD)
            return save_task_summary(task, cycles, "good_to_go")

        remaining = MAX_CYCLES - cycle
        suffix = f" — {remaining} cycle(s) remaining" if remaining else " — max cycles reached"
        log.info("Score %d > %d%s", total_score, THRESHOLD, suffix)

    final_score = cycles[-1]["total_score"] if cycles else 999
    status = "good_to_go" if final_score <= THRESHOLD else "needs_work"
    return save_task_summary(task, cycles, status)


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Overnight AI coding agent (Ollama/Qwen)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Task sources (in priority order):
  --tasks FILE     load from a JSON file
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

Scoring: each of 5 reviewers gives 0-10 (0=no issues, 10=critical).
PR approved when sum <= --threshold (default 15). Max possible: 50.
        """,
    )
    # ── Task source ──
    parser.add_argument(
        "--tasks", default=None,
        help="Path to tasks JSON file. If omitted, issues are fetched from GitHub.",
    )

    # ── Workspace ──
    parser.add_argument("--work-dir", default=".", help="Project directory where code is written")
    parser.add_argument("--base-branch", default="main", help="Git base branch (default: main)")

    # ── Model ──
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    parser.add_argument(
        "--threshold", type=int, default=DEFAULT_THRESHOLD,
        help=f"Score threshold for auto-approval (default {DEFAULT_THRESHOLD}; lower=stricter)",
    )
    parser.add_argument(
        "--max-cycles", type=int, default=DEFAULT_MAX_CYCLES,
        help=f"Max review+fix cycles per task (default {DEFAULT_MAX_CYCLES})",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these task IDs")
    parser.add_argument("--no-check", action="store_true", help="Skip Ollama connectivity check")

    # ── Git / gh aliases ──
    parser.add_argument("--git-cmd", default=None, help="git binary/alias (e.g. git.dnl_key)")
    parser.add_argument("--gh-cmd", default=None, help="gh binary/alias (e.g. gh.dnl)")

    # ── GitHub issue source ──
    parser.add_argument(
        "--github-owner", default=None,
        help="GitHub repo owner (auto-detected from remote if omitted)",
    )
    parser.add_argument(
        "--github-repo", default=None,
        help="GitHub repo name (auto-detected from remote if omitted)",
    )
    parser.add_argument(
        "--issue-labels", nargs="+", metavar="LABEL", default=None,
        help="Filter GitHub issues by label(s)",
    )
    parser.add_argument(
        "--issue-state", default=None, choices=["open", "closed", "all"],
        help="GitHub issue state to fetch (default: open)",
    )

    args = parser.parse_args()

    # ── 1. Set WORK_DIR early so config file search works ────────────────────
    global MODEL, WORK_DIR, REVIEWS_DIR, MAX_CYCLES, THRESHOLD, PROJECT_CONTEXT
    global GIT_CMD, GH_CMD, GITHUB_OWNER, GITHUB_REPO, GITHUB_ISSUE_LABELS, GITHUB_ISSUE_STATE
    WORK_DIR = Path(args.work_dir).resolve()
    REVIEWS_DIR = WORK_DIR / "reviews"

    # ── 2. Load .orchestrator.toml (CLI args override it) ────────────────────
    config_search = [WORK_DIR]
    if args.tasks:
        config_search.insert(0, Path(args.tasks).parent.resolve())
    cfg = load_config_file(config_search)

    cmds = cfg.get("commands", {})
    gh_cfg = cfg.get("github", {})

    # Priority: CLI > config file > default
    GIT_CMD = args.git_cmd or cmds.get("git", "git")
    GH_CMD = args.gh_cmd or cmds.get("gh", "gh")
    GITHUB_OWNER = args.github_owner or gh_cfg.get("owner", "")
    GITHUB_REPO = args.github_repo or gh_cfg.get("repo", "")
    GITHUB_ISSUE_LABELS = args.issue_labels or gh_cfg.get("issue_labels", [])
    GITHUB_ISSUE_STATE = args.issue_state or gh_cfg.get("issue_state", "open")

    # ── 3. Set remaining globals ──────────────────────────────────────────────
    MODEL = args.model
    MAX_CYCLES = args.max_cycles
    THRESHOLD = args.threshold

    using_github = args.tasks is None

    log.info(
        "Config — model: %s | work-dir: %s | git: %s | gh: %s | threshold: %d/50 | max-cycles: %d",
        MODEL, WORK_DIR, GIT_CMD, GH_CMD, THRESHOLD, MAX_CYCLES,
    )

    # ── 4. Pre-flight checks ─────────────────────────────────────────────────
    try:
        run_preflight_checks(need_gh=using_github)
    except RuntimeError:
        sys.exit(1)

    # ── 5. Auto-detect GitHub owner/repo from remote if still unset ──────────
    if using_github and (not GITHUB_OWNER or not GITHUB_REPO):
        detected_owner, detected_repo = detect_github_remote()
        if detected_owner:
            GITHUB_OWNER = GITHUB_OWNER or detected_owner
            GITHUB_REPO = GITHUB_REPO or detected_repo
            log.info("Auto-detected GitHub repo: %s/%s", GITHUB_OWNER, GITHUB_REPO)
        else:
            log.error(
                "Cannot detect GitHub owner/repo from remote. "
                "Set --github-owner and --github-repo, or add 'origin' remote."
            )
            sys.exit(1)

    # ── 6. Ollama connectivity ────────────────────────────────────────────────
    if not args.no_check and not check_ollama():
        log.error("Start Ollama first:  ollama serve")
        sys.exit(1)

    ensure_git_repo()

    # ── 7. Load tasks ─────────────────────────────────────────────────────────
    tasks_path: Path | None = None

    if args.tasks:
        tasks_path = Path(args.tasks)
        if not tasks_path.exists():
            log.error("Tasks file not found: %s", tasks_path)
            sys.exit(1)
        tasks: list[dict] = json.loads(tasks_path.read_text())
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
            log.error("No tasks found. Create GitHub issues or pass --tasks <file>.")
            sys.exit(1)

    # ── 8. Load project docs ─────────────────────────────────────────────────
    doc_dirs = [WORK_DIR]
    if tasks_path:
        doc_dirs.insert(0, tasks_path.parent)
    PROJECT_CONTEXT = load_project_docs(tasks_path or WORK_DIR / "_none_", WORK_DIR)

    # ── 9. Filter tasks ───────────────────────────────────────────────────────
    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]
        log.info("Running %d filtered task(s): %s", len(tasks), args.only)
    else:
        log.info("Running %d task(s)", len(tasks))

    results = []
    for i, task in enumerate(tasks, 1):
        log.info("\nTask %d/%d", i, len(tasks))
        try:
            summary = run_task(task, args.base_branch)
            results.append(summary)
        except Exception:
            log.exception("Task %s crashed", task["id"])
            results.append(
                {
                    "task_id": task["id"],
                    "task_title": task["title"],
                    "status": "error",
                    "good_to_go": False,
                    "cycles_completed": 0,
                    "final_score": None,
                    "scores_per_cycle": [],
                },
            )

    # Intentional print output for terminal summary (not logging)
    width = 62
    print(f"\n{'='*width}")
    print("OVERNIGHT RUN COMPLETE")
    print(f"{'='*width}")
    for r in results:
        icon = "✓" if r.get("good_to_go") else "✗"
        scores = " -> ".join(str(s) for s in r.get("scores_per_cycle", []))
        score_part = f" | scores: {scores}" if scores else ""
        print(f"{icon} [{r['task_id']}] {r['task_title']}")
        print(f"    status={r['status']} | cycles={r.get('cycles_completed', 0)}{score_part}")
    approved = sum(1 for r in results if r.get("good_to_go"))
    print(f"\nApproved: {approved}/{len(results)}")
    print(f"{'='*width}\n")

    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    run_out = {
        "timestamp": datetime.now(UTC).isoformat(),
        "model": MODEL,
        "threshold": THRESHOLD,
        "max_cycles": MAX_CYCLES,
        "approved": approved,
        "total": len(results),
        "results": results,
    }
    (REVIEWS_DIR / "run_summary.json").write_text(json.dumps(run_out, indent=2))
    log.info("Full results -> %s/run_summary.json", REVIEWS_DIR)


if __name__ == "__main__":
    main()
