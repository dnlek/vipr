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
as approved when the mean per-reviewer score falls at or below --threshold.

Reviewers are selected based on what changed: code → all code-specific reviewers;
config-only → security + generic; docs/images/empty → generic only.

Scoring: 0 = no issues, 10 = critical/many issues (lower mean = better code).

Usage:
    uv run orchestrator.py --tasks tasks.json --work-dir /path/to/project
    uv run orchestrator.py --tasks tasks.json --only task-001 task-003
"""

import argparse
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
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
DEFAULT_THRESHOLD = 3.0  # mean per-reviewer score ≤ this → approved (lower = better)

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
    {
        "name": "generic",
        "role": "Technical Reviewer",
        "focus": (
            "overall change quality, correctness, completeness, whether the change "
            "achieves its stated purpose, clarity, obvious mistakes or inconsistencies"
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

# ── Graceful Ctrl+C ───────────────────────────────────────────────────────────

_shutdown = False
_current_proc: subprocess.Popen | None = None


def _sigint_handler(signum: int, frame: object) -> None:
    global _shutdown
    _shutdown = True
    if _current_proc is not None:
        try:
            _current_proc.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass
    raise KeyboardInterrupt


signal.signal(signal.SIGINT, _sigint_handler)

# ── Module-level globals (reassigned by main() before any calls) ──────────────

MODEL = DEFAULT_MODEL
WORK_DIR = Path()
REVIEWS_DIR = Path("reviews")
MAX_CYCLES = DEFAULT_MAX_CYCLES
THRESHOLD = DEFAULT_THRESHOLD
PROJECT_CONTEXT = ""  # loaded from ARCHITECTURE.md and other docs in tasks dir / work dir
CHECKS_CFG: dict = {}  # pre-push lint/test commands from .orchestrator.toml [checks]

# Semantic index globals
EMBED_MODEL = "nomic-embed-text"
EMBED_BATCH_SIZE = 32
EMBED_AVAILABLE = False  # True once the project index is successfully built
# path → [(chunk_text, embedding, start_line, end_line), ...]
PROJECT_INDEX: dict[str, list[tuple[str, list[float], int, int]]] = {}
# [(source_filename, chunk_text, embedding), ...]
DOC_CHUNKS: list[tuple[str, str, list[float]]] = []

# Git / GitHub globals
GIT_CMD = "git"
GH_CMD = "gh"
USER_SHELL = os.environ.get("SHELL", "/bin/sh")
GITHUB_OWNER = ""
GITHUB_REPO = ""
GITHUB_ISSUE_LABELS: list[str] = []
GITHUB_ISSUE_STATE = "open"
SKIP_LABELS: frozenset[str] = frozenset({"wontfix", "invalid", "question"})


# ── Project documentation loader ──────────────────────────────────────────────

DOC_FILES = ["ARCHITECTURE.md", "MANIFESTO.md", "CONTRIBUTING.md", "DECISIONS.md", "README.md"]


def load_project_docs(
    tasks_path: Path, work_dir: Path,
) -> tuple[str, list[tuple[str, str]]]:
    """Read architecture and design docs. Returns (concatenated_text, [(name, text), ...])."""
    docs: list[str] = []
    raw: list[tuple[str, str]] = []
    seen: set[Path] = set()
    for search_dir in [tasks_path.parent.resolve(), work_dir]:
        for name in DOC_FILES:
            p = (search_dir / name).resolve()
            if p not in seen and p.exists():
                seen.add(p)
                text = p.read_text()
                raw.append((name, text))
                docs.append(f"=== {name} ===\n{text}")
                log.info("Loaded project doc: %s", p)
    if not docs:
        log.info("No project docs found (ARCHITECTURE.md etc.) — proceeding without context")
    return "\n\n".join(docs), raw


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


# ── Shell command runner (resolves aliases via interactive shell) ──────────────

def _run(
    cmd: str,
    args: list[str],
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    """Run cmd; if not in PATH (e.g. a shell alias), fall back to $SHELL -i -c."""
    global _current_proc
    if shutil.which(cmd) is not None:
        full_cmd: list[str] = [cmd, *args]
    else:
        # -i loads aliases; we use Popen + explicit signal forwarding so that
        # Ctrl+C still terminates the interactive shell rather than leaving it
        # blocking Python in waitpid.
        full_cmd = [USER_SHELL, "-i", "-c", shlex.join([cmd, *args])]

    proc = subprocess.Popen(full_cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    _current_proc = proc
    try:
        stdout, stderr = proc.communicate()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    finally:
        _current_proc = None

    result = subprocess.CompletedProcess(full_cmd, proc.returncode, stdout, stderr)
    if check and result.returncode != 0:
        if result.stderr:
            log.error("Command %r stderr: %s", cmd, result.stderr.strip())
        if result.stdout:
            log.error("Command %r stdout: %s", cmd, result.stdout.strip())
        raise subprocess.CalledProcessError(
            result.returncode, cmd, result.stdout, result.stderr
        )
    return result


# ── GitHub / gh CLI helpers ───────────────────────────────────────────────────

def gh_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run a gh CLI command (uses the configured GH_CMD alias)."""
    return _run(GH_CMD, args, check=check)


def detect_github_remote() -> tuple[str, str]:
    """Parse owner and repo from the git remote origin URL. Returns ('', '') on failure."""
    result = _run(GIT_CMD, ["remote", "get-url", "origin"], cwd=WORK_DIR, check=False)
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
    r = _run(GIT_CMD, ["--version"], check=False)
    if r.returncode != 0:
        errors.append(
            f"git command not found: '{GIT_CMD}'. "
            "Set --git-cmd or [commands] git in .orchestrator.toml"
        )
    else:
        log.info("git OK: %s", r.stdout.strip())

    # ── gh ──
    if need_gh:
        r = _run(GH_CMD, ["--version"], check=False)
        if r.returncode != 0:
            errors.append(
                f"gh command not found: '{GH_CMD}'. "
                "Install from cli.github.com or set --gh-cmd / [commands] gh in .orchestrator.toml"
            )
        else:
            log.info("gh OK: %s", r.stdout.splitlines()[0].strip())

        r = _run(GH_CMD, ["auth", "status"], check=False)
        if r.returncode != 0:
            errors.append(
                f"gh is not authenticated (run: {GH_CMD} auth login).\n"
                f"  {r.stderr.strip()}"
            )
        else:
            log.info("gh auth: OK")

    # ── remote origin ──
    r = _run(GIT_CMD, ["remote", "get-url", "origin"], cwd=WORK_DIR, check=False)
    if r.returncode != 0:
        warnings.append(
            "No 'origin' remote configured. Branches stay local. "
            f"Add one with: {GIT_CMD} remote add origin <url>"
        )
    else:
        log.info("origin: %s", r.stdout.strip())

    # ── working tree ──
    r = _run(GIT_CMD, ["status", "--porcelain"], cwd=WORK_DIR, check=False)
    if r.stdout.strip():
        warnings.append("Working tree has uncommitted changes — agent commits may include them")

    for w in warnings:
        log.warning("Pre-flight: %s", w)
    if errors:
        for e in errors:
            log.error("Pre-flight FAILED: %s", e)
        raise RuntimeError(f"{len(errors)} pre-flight check(s) failed — see above")


def _refresh_task_queue(
    using_github: bool,
    tasks_path: Path | None,
    completed_ids: set[str],
    only: list[str] | None,
) -> list[dict]:
    """Re-fetch tasks from source and return those not yet completed."""
    try:
        if using_github:
            fresh = fetch_github_issues(
                labels=GITHUB_ISSUE_LABELS or None,
                state=GITHUB_ISSUE_STATE,
            )
        elif tasks_path:
            fresh = json.loads(tasks_path.read_text())
        else:
            return []
    except Exception as exc:
        log.warning("Task refresh failed: %s — keeping current queue", exc)
        return []

    remaining = [t for t in fresh if t["id"] not in completed_ids]
    if only:
        remaining = [t for t in remaining if t["id"] in only]
    if using_github:
        remaining.sort(key=lambda t: (
            0 if "bug" in t.get("tags", []) else 1,
            t.get("_github_issue_number", 0),
        ))
    return remaining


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
        issue_labels = {lb["name"] for lb in issue.get("labels", [])}
        skipped = issue_labels & SKIP_LABELS
        if skipped:
            log.info("  #%d: skipping (%s)", issue["number"], ", ".join(sorted(skipped)))
            continue
        body = (issue.get("body") or "").strip()
        tasks.append({
            "id": f"issue-{issue['number']}",
            "title": issue["title"],
            "description": body or f"Implement: {issue['title']}",
            "tags": list(issue_labels),
            "files": [],
            "_github_issue_number": issue["number"],
        })
        log.info("  #%d: %s", issue["number"], issue["title"])

    log.info("Fetched %d issue(s) as tasks", len(tasks))
    return tasks


# ── GitHub PR helpers ─────────────────────────────────────────────────────────

def github_configured() -> bool:
    """True when we have enough info to push branches and create PRs."""
    return bool(GITHUB_OWNER and GITHUB_REPO)


def gh_push_branch(branch: str) -> None:
    log.info("Pushing branch %s to origin...", branch)
    _run(GIT_CMD, ["push", "-u", "origin", branch], cwd=WORK_DIR)


def gh_create_or_get_pr(branch: str, base_branch: str, task: dict) -> tuple[int, str]:
    """Create a PR for this branch (or return existing). Returns (pr_number, pr_url)."""
    repo_flag = ["--repo", f"{GITHUB_OWNER}/{GITHUB_REPO}"]

    # Check for existing PR on this branch
    existing = gh_run(
        ["pr", "list", "--head", branch, "--json", "number,url", "--limit", "1", *repo_flag],
        check=False,
    )
    if existing.returncode == 0:
        prs = json.loads(existing.stdout or "[]")
        if prs:
            log.info("Found existing PR #%d: %s", prs[0]["number"], prs[0]["url"])
            return prs[0]["number"], prs[0]["url"]

    # Build PR body — reference the originating issue if present
    issue_num = task.get("_github_issue_number")
    close_ref = f"\n\nCloses #{issue_num}" if issue_num else ""
    body = (
        f"{task.get('description', task['title'])}"
        f"{close_ref}\n\n"
        f"---\n*Automated by overnight orchestrator — model: {MODEL}*"
    )

    with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(body)
        tmp = f.name
    try:
        result = gh_run(
            [
                "pr", "create",
                "--title", task["title"],
                "--body-file", tmp,
                "--base", base_branch,
                "--head", branch,
                *repo_flag,
            ]
        )
    finally:
        os.unlink(tmp)
    pr_url = result.stdout.strip()
    log.info("Created PR: %s", pr_url)

    m = re.search(r"/pull/(\d+)", pr_url)
    if not m:
        raise RuntimeError(f"Could not parse PR number from: {pr_url}")
    return int(m.group(1)), pr_url


def gh_post_comment(pr_number: int, body: str) -> None:
    repo_flag = ["--repo", f"{GITHUB_OWNER}/{GITHUB_REPO}"]
    with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(body)
        tmp = f.name
    try:
        gh_run(["pr", "comment", str(pr_number), "--body-file", tmp, *repo_flag])
    finally:
        os.unlink(tmp)


def gh_label_issue(issue_number: int, label: str) -> None:
    repo_flag = ["--repo", f"{GITHUB_OWNER}/{GITHUB_REPO}"]
    gh_run(["issue", "edit", str(issue_number), "--add-label", label, *repo_flag], check=False)
    log.info("  Labelled issue #%d as '%s'", issue_number, label)


def gh_fetch_pr_comments(pr_number: int) -> str:
    """Fetch human PR comments — general comments, formal review bodies, and inline annotations."""
    repo_flag = ["--repo", f"{GITHUB_OWNER}/{GITHUB_REPO}"]
    parts: list[str] = []

    # General timeline comments + formal review bodies
    result = gh_run(
        ["pr", "view", str(pr_number), "--json", "comments,reviews", *repo_flag],
        check=False,
    )
    if result.returncode == 0:
        data = json.loads(result.stdout or "{}")
        n_comments = 0
        n_reviews = 0
        for c in data.get("comments", []):
            author = c.get("author", {}).get("login", "reviewer")
            body = c.get("body", "").strip()
            if body:
                parts.append(f"[{author} — comment]:\n{body}")
                n_comments += 1
        for r in data.get("reviews", []):
            author = r.get("author", {}).get("login", "reviewer")
            body = r.get("body", "").strip()
            state = r.get("state", "")
            if body:
                parts.append(f"[{author} — review ({state})]:\n{body}")
                n_reviews += 1
        log.info("  PR #%d — %d timeline comment(s), %d review body/bodies", pr_number, n_comments, n_reviews)
    else:
        log.warning("  PR #%d — gh pr view failed (rc=%d)", pr_number, result.returncode)

    # Inline review comments (line-level annotations)
    api_result = gh_run(
        ["api", f"repos/{GITHUB_OWNER}/{GITHUB_REPO}/pulls/{pr_number}/comments"],
        check=False,
    )
    if api_result.returncode == 0:
        inline = json.loads(api_result.stdout or "[]")
        n_inline = 0
        for c in inline:
            author = c.get("user", {}).get("login", "reviewer")
            path = c.get("path", "?")
            line = c.get("line") or c.get("original_line") or "?"
            body = c.get("body", "").strip()
            if body:
                parts.append(f"[{author} — inline {path}:{line}]:\n{body}")
                n_inline += 1
        log.info("  PR #%d — %d inline comment(s)", pr_number, n_inline)
    else:
        log.warning("  PR #%d — gh api inline comments failed (rc=%d)", pr_number, api_result.returncode)

    if not parts:
        log.info("  PR #%d — no comments fetched", pr_number)
        return ""
    log.info("  PR #%d — fetched %d comment(s)", pr_number, len(parts))
    return "\n\n---\n\n".join(parts)


def format_review_comment(review: dict, cycle: int) -> str:
    """Format one review perspective as a GitHub PR comment body."""
    perspective = review.get("perspective", "unknown")
    role = review.get("role", perspective)
    score = review.get("score", 0)
    verdict = review.get("verdict", "unknown")
    icon = "✅" if verdict == "approve" else "🔄"
    lines = [
        f"### [{perspective}] Review — Cycle {cycle} — Score: **{score}/10** — {icon} {verdict}",
        f"**Role:** {role}",
        f"**Summary:** {review.get('summary', '')}",
    ]
    action_items = review.get("action_items", [])
    if action_items:
        lines.append("\n**Action items:**")
        for item in action_items:
            if isinstance(item, dict):
                loc = item.get("file", "?")
                if item.get("line"):
                    loc += f":{item['line']}"
                lines.append(
                    f"- `{loc}` — {item.get('problem', '')}  \n"
                    f"  **Fix:** {item.get('fix', '')}"
                )
            else:
                lines.append(f"- {item}")
    elif review.get("issues") or review.get("suggestions"):
        if review.get("issues"):
            lines.append("\n**Issues found:**")
            lines.extend(f"- {i}" for i in review["issues"])
        if review.get("suggestions"):
            lines.append("\n**Suggestions:**")
            lines.extend(f"- {s}" for s in review["suggestions"])
    return "\n".join(lines)


def format_cycle_summary_comment(cycle: int, reviews: list[dict], total: int) -> str:
    """Format a cycle summary table as a GitHub PR comment body."""
    max_score = len(reviews) * 10
    avg = total / len(reviews) if reviews else 0.0
    approvals = sum(1 for r in reviews if r.get("verdict") == "approve")
    rows = "\n".join(
        f"| {r.get('perspective', '?')} | {r.get('score', 0)}/10 "
        f"| {'✅' if r.get('verdict') == 'approve' else '🔄'} {r.get('verdict', '?')} |"
        for r in reviews
    )
    status = (
        f"✅ **APPROVED** — avg {avg:.1f}/10.0 ≤ threshold {THRESHOLD:.1f}"
        if avg <= THRESHOLD
        else f"🔄 **Requesting changes** — avg {avg:.1f}/10.0 > threshold {THRESHOLD:.1f}"
    )
    return (
        f"## Cycle {cycle} Review Summary\n\n"
        f"Active reviewers: {len(reviews)} | **Avg score: {avg:.1f}/10.0** | Total: {total}/{max_score}\n\n"
        f"| Perspective | Score | Verdict |\n"
        f"|-------------|-------|---------|\n"
        f"{rows}\n\n"
        f"**Approvals:** {approvals}/{len(reviews)}\n\n"
        f"{status}"
    )


# ── Ollama ────────────────────────────────────────────────────────────────────

def ollama_chat(messages: list[dict], temperature: float = 0.2, max_tokens: int = 8192) -> str:
    # Run the blocking request in a daemon thread so SIGINT (Ctrl+C) is
    # delivered to the main thread even while the socket is waiting.
    result_holder: list[str | None] = [None]
    exc_holder: list[BaseException | None] = [None]

    def _call() -> None:
        try:
            resp = requests.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    "model": MODEL,
                    "messages": messages,
                    "stream": False,
                    "options": {
                        "temperature": temperature,
                        "num_ctx": 32768,
                        "num_predict": max_tokens,
                    },
                },
                timeout=900,  # 15-minute cap; large models can be slow
            )
            resp.raise_for_status()
            result_holder[0] = resp.json()["message"]["content"]
        except BaseException as exc:
            exc_holder[0] = exc

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    while t.is_alive():
        t.join(timeout=0.5)
        if _shutdown:
            raise KeyboardInterrupt
    if exc_holder[0] is not None:
        raise exc_holder[0]
    return result_holder[0]  # type: ignore[return-value]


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

    parallel = os.environ.get("OLLAMA_NUM_PARALLEL", "2")
    if int(parallel) < 2:
        log.warning(
            "OLLAMA_NUM_PARALLEL=%s — reviewers will queue instead of running in parallel. "
            "Set OLLAMA_NUM_PARALLEL=5 for full speedup (requires enough VRAM).",
            parallel,
        )
    else:
        log.info("OLLAMA_NUM_PARALLEL=%s — parallel reviews enabled", parallel)
    return True


# ── JSON extraction ───────────────────────────────────────────────────────────

def _log_thinking(raw: str, tag: str = "") -> None:
    """Log the <think> block from a Qwen3 response if one is present."""
    m = re.search(r"<think>([\s\S]*?)</think>", raw or "")
    if not m:
        return
    thinking = m.group(1).strip()
    if not thinking:
        return
    prefix = f"[{tag}] " if tag else ""
    body = thinking[:2000]
    suffix = f"\n  ... (+{len(thinking) - 2000} chars)" if len(thinking) > 2000 else ""
    log.info("  %sThinking (%d chars):\n%s%s", prefix, len(thinking), body, suffix)


def extract_json(text: str) -> Any:
    # Strip Qwen3 chain-of-thought blocks before parsing
    text = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()
    if not text or ('{' not in text and '[' not in text):
        return None

    # Code fence takes priority
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            pass

    # Scan left-to-right for the first position that starts a valid JSON value.
    # raw_decode() tolerates trailing prose, so {…}\nsome text works fine.
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in ('{', '['):
            try:
                obj, _ = decoder.raw_decode(text, i)
                return obj
            except json.JSONDecodeError:
                pass

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def ollama_chat_json(messages: list[dict], temperature: float = 0.2, max_tokens: int = 32768) -> Any:
    """Call ollama_chat and retry once with a strict JSON reminder if parsing fails."""
    raw = ollama_chat(messages, temperature, max_tokens=max_tokens)
    if not raw or not raw.strip():
        log.warning("Empty response from model — skipping parse")
        return None
    _log_thinking(raw)
    clean = re.sub(r"<think>[\s\S]*?</think>", "", raw).strip()
    log.info("  Response: %d chars (clean: %d)", len(raw), len(clean))
    result = extract_json(raw)
    if result is not None:
        return result
    snippet = clean[:300].replace("\n", " ")
    # Log the specific JSON error position to help diagnose failures
    try:
        json.loads(clean)
    except json.JSONDecodeError as exc:
        log.warning(
            "Response did not parse as JSON (line %d col %d: %s) — retrying\n  snippet: %r",
            exc.lineno, exc.colno, exc.msg, snippet,
        )
    else:
        log.warning("Response did not parse as JSON — retrying with strict reminder\n  snippet: %r", snippet)
    retry_messages = [
        *messages,
        {"role": "assistant", "content": raw},
        {"role": "user", "content": "Reply with ONLY the JSON object. Start with { end with }."},
    ]
    raw2 = ollama_chat(retry_messages, temperature=0.0, max_tokens=max_tokens)
    if not raw2 or not raw2.strip():
        log.warning("Empty retry response from model")
        return None
    result2 = extract_json(raw2)
    if result2 is None:
        snippet2 = re.sub(r"<think>[\s\S]*?</think>", "", raw2).strip()[:300].replace("\n", " ")
        log.warning("Retry also failed to parse as JSON\n  snippet: %r", snippet2)
    return result2


# ── Git helpers ───────────────────────────────────────────────────────────────

def git_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return _run(GIT_CMD, args, cwd=WORK_DIR, check=check)


def ensure_git_repo() -> None:
    if (WORK_DIR / ".git").exists():
        return
    log.info("Initializing git repo in %s", WORK_DIR)
    # Modern git supports -b; fall back for older versions
    r = _run(GIT_CMD, ["init", "-b", "main"], cwd=WORK_DIR, check=False)
    if r.returncode != 0:
        _run(GIT_CMD, ["init"], cwd=WORK_DIR, check=False)
    # Set local identity so commits work even without global git config
    for key, val in [
        ("user.email", "agent@overnight.local"),
        ("user.name", "Overnight Agent"),
    ]:
        existing = _run(GIT_CMD, ["config", key], cwd=WORK_DIR, check=False)
        if not existing.stdout.strip():
            _run(GIT_CMD, ["config", "--local", key, val], cwd=WORK_DIR, check=False)
    git_run(["commit", "--allow-empty", "-m", "chore: initial commit"])


def create_task_branch(branch: str, base: str) -> None:
    commit_all("chore: commit review artifacts")
    fetch_r = _run(GIT_CMD, ["fetch", "origin", base], cwd=WORK_DIR, check=False)
    if fetch_r.returncode == 0:
        log.info("Fetched origin/%s", base)
    else:
        log.warning("Could not fetch origin/%s — using local branch as-is", base)
    r = _run(GIT_CMD, ["checkout", base], cwd=WORK_DIR, check=False)
    if r.returncode != 0:
        log.warning(
            "git checkout %s failed: %s — cleaning working tree and retrying",
            base, (r.stderr or r.stdout).strip(),
        )
        _run(GIT_CMD, ["clean", "-fd"], cwd=WORK_DIR, check=False)
        git_run(["checkout", "-f", base])
    elif fetch_r.returncode == 0:
        _run(GIT_CMD, ["reset", "--hard", f"origin/{base}"], cwd=WORK_DIR, check=False)
        log.info("Reset %s to origin/%s", base, base)
    result = git_run(["checkout", "-b", branch], check=False)
    if result.returncode != 0:
        git_run(["checkout", branch])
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


# ── RAG helpers ───────────────────────────────────────────────────────────────

def _tokenize_for_rag(text: str) -> list[str]:
    return re.findall(r'[a-zA-Z0-9_]+', text.lower())


def rag_retrieve(
    query: str,
    files: list[tuple[str, str]],
    top_k: int = 10,
    chunk_lines: int = 50,
) -> list[tuple[str, str, int, int]]:
    """Return top-K relevant chunks from files scored by term overlap with query.

    Each result is (path, chunk_text, start_line, end_line).
    """
    query_terms = set(_tokenize_for_rag(query))
    candidates: list[tuple[str, str, float, int, int]] = []
    for path, content in files:
        lines = content.splitlines()
        for i in range(0, max(1, len(lines)), chunk_lines):
            chunk_slice = lines[i:i + chunk_lines]
            chunk = "\n".join(chunk_slice)
            if not chunk.strip():
                continue
            chunk_terms = _tokenize_for_rag(chunk)
            overlap = len(query_terms & set(chunk_terms))
            score = overlap / (len(chunk_terms) + 1)
            candidates.append((path, chunk, score, i, i + len(chunk_slice) - 1))
    if not candidates:
        return []
    candidates.sort(key=lambda x: x[2], reverse=True)
    seen: set[tuple[str, int]] = set()
    result: list[tuple[str, str, int, int]] = []
    for path, chunk, _score, start, end in candidates:
        if (path, start) not in seen:
            seen.add((path, start))
            result.append((path, chunk, start, end))
            if len(result) >= top_k:
                break
    return result


# ── Pre-push checks ───────────────────────────────────────────────────────────

def run_pre_push_checks() -> None:
    """Run configured lint/test commands before pushing. Logs results; never blocks the push."""
    if not CHECKS_CFG:
        return
    for name, cmd in CHECKS_CFG.items():
        log.info("Pre-push %s: %s", name, cmd)
        r = subprocess.run(
            cmd, shell=True, cwd=WORK_DIR,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        if r.returncode == 0:
            log.info("  %s passed", name)
        else:
            out = (r.stdout or "").strip()[:800]
            log.warning("  %s FAILED (rc=%d):\n%s", name, r.returncode, out)


# ── Semantic index ────────────────────────────────────────────────────────────

# Extensions excluded from project indexing (binaries, media, generated assets)
_SKIP_EXTENSIONS = frozenset({
    '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp', '.bmp', '.tiff',
    '.zip', '.tar', '.gz', '.bz2', '.bin', '.exe', '.dll', '.so', '.dylib',
    '.woff', '.woff2', '.ttf', '.eot', '.otf',
    '.mp4', '.mp3', '.wav', '.pdf', '.mov', '.avi',
    '.lock', '.snap', '.map',
    '.pyc', '.pyo', '.class',
})
_MAX_FILE_BYTES = 100_000  # skip files larger than 100 KB (minified JS, generated, etc.)


def ollama_embed_batch(texts: list[str]) -> list[list[float]]:
    resp = requests.post(
        f"{OLLAMA_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["embeddings"]


def cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def _embed_with_progress(texts: list[str], label: str = "") -> list[list[float]]:
    """Embed texts in batches with progress logging. Returns [] on failure."""
    results: list[list[float]] = []
    total = len(texts)
    tag = f"[{label}] " if label else ""
    for i in range(0, total, EMBED_BATCH_SIZE):
        batch = texts[i:i + EMBED_BATCH_SIZE]
        try:
            results.extend(ollama_embed_batch(batch))
        except Exception as exc:
            log.warning("  %sEmbedding failed: %s — falling back to BM25/full context", tag, exc)
            return []
        done = min(i + EMBED_BATCH_SIZE, total)
        if done == total or done % (EMBED_BATCH_SIZE * 8) == 0:
            log.info("  %s%d/%d embedded", tag, done, total)
    return results


def _chunk_by_heading(text: str, source: str, max_chars: int = 1800) -> list[tuple[str, str]]:
    """Split markdown text into (source, chunk) pairs by heading boundaries."""
    sections = re.split(r'(?m)^(?=#{1,3} )', text)
    result: list[tuple[str, str]] = []
    for sec in sections:
        sec = sec.strip()
        if not sec:
            continue
        if len(sec) <= max_chars:
            result.append((source, sec))
        else:
            lines = sec.splitlines()
            buf: list[str] = []
            buf_len = 0
            for line in lines:
                if buf_len + len(line) > max_chars and buf:
                    result.append((source, "\n".join(buf)))
                    buf, buf_len = [line], len(line)
                else:
                    buf.append(line)
                    buf_len += len(line)
            if buf:
                result.append((source, "\n".join(buf)))
    return result


def _get_project_files() -> list[Path]:
    """Return git-tracked text files in WORK_DIR, respecting .gitignore."""
    r = _run(GIT_CMD, ["ls-files"], cwd=WORK_DIR, check=False)
    if r.returncode != 0:
        return []
    paths = []
    for line in r.stdout.splitlines():
        p = WORK_DIR / line.strip()
        if (
            p.suffix.lower() not in _SKIP_EXTENSIONS
            and p.is_file()
            and p.stat().st_size <= _MAX_FILE_BYTES
        ):
            paths.append(p)
    return paths


def build_project_index() -> None:
    """Index all git-tracked source files in WORK_DIR using semantic embeddings."""
    global PROJECT_INDEX, EMBED_AVAILABLE
    files = _get_project_files()
    if not files:
        log.info("Semantic index: no indexable files found")
        return
    log.info("Building semantic project index: %d file(s)...", len(files))

    doc_names = frozenset(DOC_FILES)
    all_chunks: list[tuple[str, str, int, int]] = []
    for p in files:
        if p.name in doc_names:
            continue  # doc files are indexed separately by build_doc_index
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = str(p.relative_to(WORK_DIR))
        lines = content.splitlines()
        for i in range(0, max(1, len(lines)), 50):
            chunk_slice = lines[i:i + 50]
            chunk = "\n".join(chunk_slice)
            if chunk.strip():
                all_chunks.append((rel, chunk, i, i + len(chunk_slice) - 1))

    log.info("  %d chunks across %d file(s) — embedding...", len(all_chunks), len(files))
    embeddings = _embed_with_progress([c[1] for c in all_chunks])
    if not embeddings:
        return

    for (path, chunk, start, end), emb in zip(all_chunks, embeddings, strict=True):
        PROJECT_INDEX.setdefault(path, []).append((chunk, emb, start, end))
    EMBED_AVAILABLE = True
    log.info("  Project index ready: %d files, %d chunks", len(PROJECT_INDEX), len(all_chunks))


def build_doc_index(raw_docs: list[tuple[str, str]]) -> None:
    """Build semantic index over project documentation chunks."""
    global DOC_CHUNKS
    if not raw_docs:
        return
    all_chunks: list[tuple[str, str]] = []
    for source, text in raw_docs:
        all_chunks.extend(_chunk_by_heading(text, source))
    if not all_chunks:
        return
    log.info("Building doc index: %d chunk(s) from %d file(s)...", len(all_chunks), len(raw_docs))
    embeddings = _embed_with_progress([c[1] for c in all_chunks], label="docs")
    if not embeddings:
        return
    DOC_CHUNKS = [(src, chunk, emb) for (src, chunk), emb in zip(all_chunks, embeddings, strict=True)]
    log.info("  Doc index ready: %d chunks", len(DOC_CHUNKS))


def semantic_retrieve(
    query: str,
    restrict_to: list[str] | None = None,
    top_k: int = 10,
) -> list[tuple[str, str, int, int]]:
    """Semantic search over PROJECT_INDEX. restrict_to limits search to those file paths."""
    if not PROJECT_INDEX:
        return []
    try:
        query_emb = ollama_embed_batch([query])[0]
    except Exception as exc:
        log.warning("  semantic_retrieve embed failed: %s", exc)
        return []
    search_space = (
        {k: v for k, v in PROJECT_INDEX.items() if k in restrict_to}
        if restrict_to else PROJECT_INDEX
    )
    scored: list[tuple[float, str, str, int, int]] = []
    for path, chunks in search_space.items():
        for chunk, emb, start, end in chunks:
            scored.append((cosine_sim(query_emb, emb), path, chunk, start, end))
    scored.sort(reverse=True)
    return [(p, c, s, e) for _, p, c, s, e in scored[:top_k]]


DOC_RETRIEVE_TOP_K = 3
DOC_RETRIEVE_MIN_SCORE = 0.4  # drop sections below this cosine similarity


def doc_retrieve(query: str) -> str:
    """Return the most relevant doc sections for query, or full PROJECT_CONTEXT as fallback."""
    if not DOC_CHUNKS:
        return PROJECT_CONTEXT
    try:
        query_emb = ollama_embed_batch([query])[0]
    except Exception:
        return PROJECT_CONTEXT
    scored = sorted(
        ((cosine_sim(query_emb, emb), src, chunk) for src, chunk, emb in DOC_CHUNKS),
        reverse=True,
    )
    selected = [
        (score, src, chunk)
        for score, src, chunk in scored[:DOC_RETRIEVE_TOP_K]
        if score >= DOC_RETRIEVE_MIN_SCORE
    ]
    if not selected:
        return ""
    scores_str = "/".join(f"{s:.2f}" for s, _, _ in selected)
    log.info("  doc_retrieve: %d/%d sections (scores: %s)", len(selected), len(scored), scores_str)
    parts = [f"=== {src} ===\n{chunk}" for _, src, chunk in selected]
    return "\n\n".join(parts)


# ── Prompt templates ──────────────────────────────────────────────────────────

IMPL_SYSTEM = """\
You are an expert software engineer. Implement the task completely and correctly.
Be concise: no explanations, no comments in code unless essential, no filler text.
Return ONLY a valid JSON object — no prose, no markdown outside the JSON:
{
  "files": [
    {"path": "relative/path/from/project/root.ext", "content": "<full file content>"}
  ],
  "summary": "one-line description of what was implemented",
  "notes": "one sentence: key decisions or trade-offs only"
}"""

FIX_SYSTEM = """\
You are an expert software engineer addressing code review feedback.
Be concise: change only what the feedback requires, no extra refactoring.
Return ONLY a valid JSON object:
{
  "files": [
    {"path": "relative/path", "content": "<complete updated file content>"}
  ],
  "summary": "one-line description of what changed",
  "addressed": ["one-sentence description per fix"],
  "deferred": ["one-sentence reason per deferred item"]
}"""

REVIEW_SYSTEM = """\
You are a {role} conducting a pull request review.
Focus ONLY on your area: {name}.
Return ONLY a valid JSON object:
{{
  "perspective": "{name}",
  "score": <integer 0-10; 0 = no issues found, 10 = critical or many issues>,
  "action_items": [
    {{
      "file": "path/to/file.py",
      "line": <line number from the diff, or null if file-level>,
      "problem": "specific description of what is wrong — name the actual code, value, or pattern",
      "fix": "exact change or concrete approach needed — not a vague suggestion"
    }}
  ],
  "verdict": "approve" or "request_changes",
  "summary": "one sentence"
}}
Rules:
- Each action item must reference a specific file from the diff; include line number where possible.
- "problem" and "fix" must be concrete — cite the actual identifier, value, or code pattern involved.
- Score 0 and use an empty action_items array (or omit it) if you find nothing wrong in your area.
- Only include items relevant to {name}."""


# ── Agent calls ───────────────────────────────────────────────────────────────

def implement(task: dict) -> dict:
    log.info("Implementing: %s", task["title"])
    query = f"{task['title']}\n{task['description']}"

    restrict = task.get("files") or None
    if EMBED_AVAILABLE:
        log.info("  Semantic retrieval (scope: %s)...", "task files" if restrict else "all files")
        retrieved = semantic_retrieve(query, restrict_to=restrict)
    else:
        raw_files: list[tuple[str, str]] = []
        for fp in task.get("files", []):
            p = WORK_DIR / fp
            if p.exists():
                raw_files.append((fp, p.read_text()))
        log.info("  BM25 retrieval over %d file(s)...", len(raw_files))
        retrieved = rag_retrieve(query, raw_files) if raw_files else []

    doc_ctx = doc_retrieve(query)
    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"task.description [{len(task['description'])}]",
    ]
    if doc_ctx:
        ctx_parts.insert(0, f"architecture [{len(doc_ctx)}]")
    context_blocks = ""
    for path, chunk, start, end in retrieved:
        ctx_parts.append(f"{path}:L{start}-{end} [{len(chunk)}]")
        context_blocks += f"\n\n--- {path} (lines {start}-{end}) ---\n{chunk}"
    log.info("  Context: %s", ", ".join(ctx_parts))
    log.info("  Calling model (%s)...", MODEL)

    user_msg = f"Task: {task['title']}\n\n{task['description']}"
    if context_blocks:
        user_msg += f"\n\nRelevant file sections (RAG-retrieved):{context_blocks}"
    if doc_ctx:
        user_msg = (
            f"PROJECT ARCHITECTURE AND CONSTRAINTS (read carefully and follow strictly):\n"
            f"{doc_ctx}\n\n{'─'*60}\n\n{user_msg}"
        )

    result = ollama_chat_json(
        [
            {"role": "system", "content": IMPL_SYSTEM},
            {"role": "user", "content": user_msg},
        ]
    )
    if not result or "files" not in result:
        log.info("  Implementation returned no files — skipping cycle")
        return {"files": [], "summary": "parse error", "notes": ""}
    log.info("  Done: %d file(s) — %s", len(result.get("files", [])), result.get("summary", ""))
    return result


def apply_fixes(
    task: dict,
    current_files: list[dict],
    reviews: list[dict],
    pr_context: str | None = None,
) -> dict:
    log.info("Applying fixes from review feedback")
    files_text = "\n\n".join(f"--- {f['path']} ---\n{f['content']}" for f in current_files)

    review_text = ""
    for r in reviews:
        if r.get("verdict") == "approve":
            continue
        review_text += (
            f"\n## {r.get('role', r.get('perspective'))} (score {r.get('score')}/10)\n"
        )
        for item in r.get("action_items", []):
            if isinstance(item, dict):
                loc = item.get("file", "?")
                if item.get("line"):
                    loc += f":{item['line']}"
                review_text += f"  [{loc}] Problem: {item.get('problem', '')}\n"
                review_text += f"  [{loc}] Fix: {item.get('fix', '')}\n"
            else:
                review_text += f"  Item: {item}\n"
        for issue in r.get("issues", []):
            review_text += f"  Issue: {issue}\n"
        for sug in r.get("suggestions", []):
            review_text += f"  Suggestion: {sug}\n"
    if not review_text.strip():
        review_text = "(all reviewers approved — no changes needed)"

    if pr_context:
        review_text += f"\n\nAdditional human reviewer comments (address these too):\n{pr_context}"

    sep = "─" * 60
    doc_ctx = doc_retrieve(f"{task['title']}\n{task.get('description', '')}")
    arch_prefix = (
        f"PROJECT ARCHITECTURE AND CONSTRAINTS (follow strictly):\n{doc_ctx}\n\n{sep}\n\n"
        if doc_ctx
        else ""
    )

    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"review_text [{len(review_text)}]",
    ]
    if doc_ctx:
        ctx_parts.insert(0, f"architecture [{len(doc_ctx)}]")
    for f in current_files:
        ctx_parts.append(f"{f['path']} [{len(f['content'])}]")
    log.info("  Context: %s", ", ".join(ctx_parts))
    log.info("  Calling model (%s)...", MODEL)

    result = ollama_chat_json(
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
    if not result or "files" not in result:
        log.warning("  Fix response did not parse — returning unchanged files")
        return {"files": current_files, "summary": "parse error"}
    log.info("  Done: %d file(s) updated — %s", len(result.get("files", [])), result.get("summary", ""))
    return result


def classify_diff(diff: str) -> list[dict]:
    """Return the subset of PERSPECTIVES relevant for this diff."""
    CODE_EXTS = frozenset({
        '.py', '.js', '.ts', '.tsx', '.jsx', '.java', '.go',
        '.rb', '.php', '.c', '.cpp', '.h', '.hpp', '.cs',
        '.swift', '.kt', '.rs', '.scala', '.lua', '.sh', '.bash',
    })
    CONFIG_EXTS = frozenset({'.json', '.yaml', '.yml', '.toml', '.ini', '.cfg', '.env'})

    if diff.strip() in ("(empty diff)", "") or not diff.strip():
        log.info("Empty diff — using generic reviewer only")
        return [p for p in PERSPECTIVES if p["name"] == "generic"]

    file_paths = re.findall(r'^\+\+\+ b/(.+)$', diff, re.MULTILINE)
    if not file_paths:
        log.info("No changed files detected in diff — using generic reviewer only")
        return [p for p in PERSPECTIVES if p["name"] == "generic"]

    suffixes = {Path(f).suffix.lower() for f in file_paths}
    has_code = bool(suffixes & CODE_EXTS)
    has_config = bool(suffixes & CONFIG_EXTS)

    if not has_code and not has_config:
        log.info("Docs/images only (%s) — using generic reviewer only", sorted(suffixes))
        return [p for p in PERSPECTIVES if p["name"] == "generic"]

    if not has_code:
        log.info("Config-only change — using security + generic reviewers")
        return [p for p in PERSPECTIVES if p["name"] in {"security", "generic"}]

    code_names = {"security", "architecture", "code_quality", "qa", "design"}
    active = [p for p in PERSPECTIVES if p["name"] in code_names]
    log.info("Code changes detected — running %d code reviewers", len(active))
    return active


def _parse_plain_review(text: str, perspective: dict) -> dict:
    """Extract minimal review structure from a prose response (no JSON found)."""
    clean = re.sub(r"<think>[\s\S]*?</think>", "", text).strip()

    score = 5  # neutral default
    m = re.search(r'\b(\d+)\s*/\s*10\b', clean)
    if m:
        score = min(10, max(0, int(m.group(1))))
    else:
        m = re.search(r'score[:\s]+(\d+)', clean, re.IGNORECASE)
        if m:
            score = min(10, max(0, int(m.group(1))))

    lower = clean.lower()
    has_approve = bool(re.search(r'\bapprove\b', lower))
    has_issues = bool(re.search(r'\bissues?\b|\bproblems?\b|\bfix\b|\bchange\b|\bconcern\b', lower))
    verdict = "approve" if (has_approve and not has_issues) or score <= 2 else "request_changes"

    return {
        "perspective": perspective["name"],
        "score": score,
        "action_items": [{"file": "?", "line": None, "problem": clean[:1000], "fix": "see summary above"}] if score > 2 else [],
        "verdict": verdict,
        "summary": clean[:300],
    }


def run_review(diff: str, task: dict, perspective: dict, cycle: int) -> dict:
    system = REVIEW_SYSTEM.format(role=perspective["role"], name=perspective["name"])
    sep = "─" * 60
    doc_ctx = doc_retrieve(f"{perspective['focus']}\n{task['title']}")
    arch_note = (
        f"PROJECT ARCHITECTURE (verify the diff conforms to this):\n{doc_ctx}\n\n{sep}\n\n"
        if doc_ctx
        else ""
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": (
            f"{arch_note}"
            f"You are reviewing as: {perspective['role']}\n"
            f"Your focus area: {perspective['focus']}\n\n"
            f"Task being implemented: {task['title']}\n"
            f"{task.get('description', '')}\n\n"
            f"Full diff (cycle {cycle}):\n{diff[:14000]}"
        )},
    ]

    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"task.description [{len(task.get('description', ''))}]",
        f"diff [{min(len(diff), 14000)}]",
    ]
    if doc_ctx:
        ctx_parts.append(f"architecture [{len(doc_ctx)}]")
    log.info("  [%s] Context: %s", perspective["name"], ", ".join(ctx_parts))

    raw = ollama_chat(messages, temperature=0.3, max_tokens=2048)
    _log_thinking(raw, tag=perspective["name"])
    result = extract_json(raw or "")

    if result is None and raw and raw.strip():
        snippet = re.sub(r"<think>[\s\S]*?</think>", "", raw).strip()[:300].replace("\n", " ")
        log.warning("Review [%s] did not parse as JSON — retrying\n  snippet: %r", perspective["name"], snippet)
        retry_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Reply with ONLY the JSON object. Start with { end with }."},
        ]
        raw2 = ollama_chat(retry_messages, temperature=0.0, max_tokens=2048)
        _log_thinking(raw2, tag=perspective["name"])
        result = extract_json(raw2 or "")

        if result is None:
            # Model returned real prose both times — salvage what we can
            best_raw = raw2 if (raw2 and raw2.strip()) else raw
            snippet2 = re.sub(r"<think>[\s\S]*?</think>", "", best_raw).strip()[:300].replace("\n", " ")
            log.warning("Review [%s] parse failed after retry — extracting from plain text\n  snippet: %r", perspective["name"], snippet2)
            result = _parse_plain_review(best_raw, perspective)

    if not result:
        log.warning("Review [%s] — empty response, recording as no findings", perspective["name"])
        result = {
            "perspective": perspective["name"],
            "score": 0,
            "action_items": [],
            "verdict": "approve",
            "summary": "empty response — no findings recorded",
        }

    result["role"] = perspective["role"]
    return result


def run_all_reviews(diff: str, task: dict, cycle: int) -> list[dict]:
    perspectives = classify_diff(diff)
    if len(perspectives) <= 1:
        # No benefit to threading a single reviewer
        r = run_review(diff, task, perspectives[0], cycle)
        log.info("  [%s] score=%s/10  verdict=%s", perspectives[0]["name"], r.get("score"), r.get("verdict"))
        return [r]

    log.info("Running %d reviewers in parallel...", len(perspectives))
    reviews: list[dict] = [{}] * len(perspectives)
    with ThreadPoolExecutor(max_workers=len(perspectives)) as executor:
        future_to_idx = {
            executor.submit(run_review, diff, task, p, cycle): (i, p)
            for i, p in enumerate(perspectives)
        }
        for future in as_completed(future_to_idx):
            i, p = future_to_idx[future]
            r = future.result()
            log.info("  [%s] score=%s/10  verdict=%s", p["name"], r.get("score"), r.get("verdict"))
            reviews[i] = r
    return reviews


# ── Persistence ───────────────────────────────────────────────────────────────

def save_cycle(
    task_id: str,
    cycle: int,
    impl: dict,
    reviews: list[dict],
    save_review_files: bool = True,
) -> int:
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
    if save_review_files:
        for r in reviews:
            (out / f"review_{r.get('perspective', 'unknown')}.json").write_text(
                json.dumps(r, indent=2)
            )

    total = sum(r.get("score", 0) for r in reviews)
    avg = total / len(reviews) if reviews else 0.0
    approvals = sum(1 for r in reviews if r.get("verdict") == "approve")
    (out / "summary.json").write_text(
        json.dumps(
            {
                "cycle": cycle,
                "timestamp": datetime.now(UTC).isoformat(),
                "total_score": total,
                "avg_score": round(avg, 2),
                "max_possible": len(reviews) * 10,
                "reviewer_count": len(reviews),
                "approvals": f"{approvals}/{len(reviews)}",
                "scores": {r.get("perspective"): r.get("score") for r in reviews},
                "verdicts": {r.get("perspective"): r.get("verdict") for r in reviews},
            },
            indent=2,
        )
    )
    log.info(
        "  Cycle %d → avg %.1f/10 (total %d/%d) | %d/%d approvals",
        cycle,
        avg,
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
        "avg_scores_per_cycle": [round(c.get("avg_score", 0.0), 2) for c in cycles],
        "final_score": cycles[-1]["total_score"] if cycles else None,
        "final_avg_score": round(cycles[-1].get("avg_score", 0.0), 2) if cycles else None,
        "threshold": THRESHOLD,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    log.info("Task %s → %s", task["id"], status)
    return summary


# ── Task orchestration ────────────────────────────────────────────────────────

def run_task(task: dict, base_branch: str, pr_base: str | None = None) -> dict:
    sep = "=" * 62
    log.info("\n%s\nTask [%s]: %s\n%s", sep, task["id"], task["title"], sep)
    branch = f"task/{task['id']}"
    create_task_branch(branch, base_branch)

    use_gh = github_configured()
    pr_number: int | None = None
    pr_url = ""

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
        write_files(new_files)

        sha = commit_all(f"[{task['id']}] cycle {cycle}: {result.get('summary', 'update')}")
        if sha is None and cycle > 1:
            log.info("No file changes detected — stopping early")
            break

        # Run lint/tests before pushing
        run_pre_push_checks()

        # Push branch and open/update PR
        if use_gh:
            try:
                gh_push_branch(branch)
                if pr_number is None:
                    pr_number, pr_url = gh_create_or_get_pr(branch, pr_base or base_branch, task)
                    log.info("PR: %s", pr_url)
            except subprocess.CalledProcessError as exc:
                log.warning("GitHub push/PR failed (%s) — falling back to local reviews", exc)
                use_gh = False

        diff = get_diff(base_branch)
        log.info("Running code reviews...")
        reviews = run_all_reviews(diff, task, cycle)

        # Post reviews to PR or save locally
        total_score = save_cycle(
            task["id"], cycle, result, reviews, save_review_files=not use_gh
        )
        avg_score = total_score / len(reviews) if reviews else 0.0

        if use_gh and pr_number:
            for review in reviews:
                gh_post_comment(pr_number, format_review_comment(review, cycle))
                log.info("  Posted [%s] review to PR #%d", review.get("perspective"), pr_number)
            gh_post_comment(pr_number, format_cycle_summary_comment(cycle, reviews, total_score))

        cycles.append(
            {"cycle": cycle, "total_score": total_score, "avg_score": avg_score, "reviews": reviews, "sha": sha},
        )

        if avg_score <= THRESHOLD:
            log.info("Avg score %.1f <= threshold %.1f — PR APPROVED", avg_score, THRESHOLD)
            if use_gh and pr_number:
                gh_post_comment(
                    pr_number,
                    f"## ✅ PR Approved\n\n"
                    f"Avg score: **{avg_score:.1f}/10.0**"
                    f" ≤ threshold {THRESHOLD:.1f} "
                    f"(total: {total_score}/{len(reviews) * 10}, {len(reviews)} reviewer(s)).\n\n"
                    f"All {cycle} review cycle(s) complete.",
                )
            return save_task_summary(task, cycles, "good_to_go")

        remaining = MAX_CYCLES - cycle
        suffix = f" — {remaining} cycle(s) remaining" if remaining else " — max cycles reached"
        log.info("Avg score %.1f > %.1f%s", avg_score, THRESHOLD, suffix)

    last_cycle = cycles[-1] if cycles else {}
    final_score = last_cycle.get("total_score", 999)
    final_avg = last_cycle.get("avg_score", 999.0)
    last_reviews = last_cycle.get("reviews", [])
    status = "good_to_go" if final_avg <= THRESHOLD else "needs_work"

    if use_gh and pr_number and status == "needs_work":
        issue_num = task.get("_github_issue_number")
        if issue_num:
            gh_label_issue(issue_num, "question")

        remaining_items = []
        for r in last_reviews:
            if r.get("verdict") != "approve":
                for item in r.get("action_items", []):
                    if isinstance(item, dict):
                        loc = item.get("file", "?")
                        if item.get("line"):
                            loc += f":{item['line']}"
                        remaining_items.append(
                            f"- `{loc}` [{r.get('perspective')}] {item.get('problem', '')}"
                        )
        items_block = ("\n" + "\n".join(remaining_items)) if remaining_items else "\n*(no specific items recorded)*"

        gh_post_comment(
            pr_number,
            f"## ⚠️ Needs human review — max cycles reached\n\n"
            f"After {MAX_CYCLES} cycle(s) the avg score is still **{final_avg:.1f}/10.0**"
            f" (threshold: {THRESHOLD:.1f}).\n\n"
            f"**Unresolved issues:**{items_block}\n\n"
            f"---\n"
            f"The originating issue has been labelled **`question`** and will be skipped on the next run.\n"
            f"To requeue: add a comment below with guidance, then remove the `question` label — "
            f"the agent will pick it up on the next run and incorporate your feedback.",
        )

    return save_task_summary(task, cycles, status)


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    # Declare all module-level globals that main() assigns to, before any use.
    global MODEL, WORK_DIR, REVIEWS_DIR, MAX_CYCLES, THRESHOLD, PROJECT_CONTEXT, CHECKS_CFG
    global GIT_CMD, GH_CMD, GITHUB_OWNER, GITHUB_REPO, GITHUB_ISSUE_LABELS, GITHUB_ISSUE_STATE
    global EMBED_MODEL, EMBED_BATCH_SIZE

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

Scoring: each reviewer gives 0-10 (0=no issues, 10=critical).
PR approved when mean per-reviewer score <= --threshold (default 3.0). Max mean: 10.0.
Reviewers selected by diff content: code→5 reviewers, config-only→2, docs/empty→1 (generic).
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
    parser.add_argument(
        "--pr-base", default=None,
        help="Branch that PRs target (default: same as --base-branch). "
             "Also configurable as 'pr_base' under [github] in .orchestrator.toml.",
    )

    # ── Model ──
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    parser.add_argument(
        "--threshold", type=float, default=DEFAULT_THRESHOLD,
        help=f"Mean per-reviewer score threshold for auto-approval (default {DEFAULT_THRESHOLD}; lower=stricter; max 10.0)",
    )
    parser.add_argument(
        "--max-cycles", type=int, default=DEFAULT_MAX_CYCLES,
        help=f"Max review+fix cycles per task (default {DEFAULT_MAX_CYCLES})",
    )
    parser.add_argument("--only", nargs="+", metavar="ID", help="Run only these task IDs")
    parser.add_argument("--no-check", action="store_true", help="Skip Ollama connectivity check")
    parser.add_argument("--no-index", action="store_true", help="Skip building the semantic project index (use BM25 + full doc context)")
    parser.add_argument("--embed-model", default=None, help=f"Ollama embedding model (default: {EMBED_MODEL})")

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
    pr_base = args.pr_base or gh_cfg.get("pr_base") or None

    # ── 3. Set remaining globals ──────────────────────────────────────────────
    MODEL = args.model
    MAX_CYCLES = args.max_cycles
    THRESHOLD = args.threshold
    CHECKS_CFG = cfg.get("checks", {})
    embed_cfg = cfg.get("embed", {})
    EMBED_MODEL = args.embed_model or embed_cfg.get("model", EMBED_MODEL)
    EMBED_BATCH_SIZE = embed_cfg.get("batch_size", EMBED_BATCH_SIZE)

    using_github = args.tasks is None

    log.info(
        "Config — model: %s | work-dir: %s | git: %s | gh: %s | threshold: %.1f/10.0 (avg) | max-cycles: %d"
        " | base-branch: %s | pr-base: %s",
        MODEL, WORK_DIR, GIT_CMD, GH_CMD, THRESHOLD, MAX_CYCLES,
        args.base_branch, pr_base or args.base_branch,
    )
    if CHECKS_CFG:
        log.info("Pre-push checks: %s", list(CHECKS_CFG.keys()))

    # ── 4. Auto-detect GitHub owner/repo from remote (always, not just for issue mode) ──
    if not GITHUB_OWNER or not GITHUB_REPO:
        detected_owner, detected_repo = detect_github_remote()
        if detected_owner:
            GITHUB_OWNER = GITHUB_OWNER or detected_owner
            GITHUB_REPO = GITHUB_REPO or detected_repo
            log.info("Auto-detected GitHub repo: %s/%s", GITHUB_OWNER, GITHUB_REPO)
        elif using_github:
            log.error(
                "Cannot detect GitHub owner/repo from remote. "
                "Set --github-owner and --github-repo, or add 'origin' remote."
            )
            sys.exit(1)

    # ── 5. Pre-flight checks ─────────────────────────────────────────────────
    need_gh = using_github or github_configured()
    try:
        run_preflight_checks(need_gh=need_gh)
    except RuntimeError:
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
        tasks.sort(key=lambda t: (
            0 if "bug" in t.get("tags", []) else 1,
            t.get("_github_issue_number", 0),
        ))
        log.info("Task order: %s", [t["id"] for t in tasks])

    # ── 8. Load project docs and build semantic indexes ──────────────────────
    PROJECT_CONTEXT, raw_docs = load_project_docs(tasks_path or WORK_DIR / "_none_", WORK_DIR)

    if not args.no_index:
        log.info("Embed model: %s | batch: %d", EMBED_MODEL, EMBED_BATCH_SIZE)
        build_project_index()
        build_doc_index(raw_docs)
        if not EMBED_AVAILABLE:
            log.warning(
                "Semantic index unavailable — run: ollama pull %s  (or pass --no-index to suppress)",
                EMBED_MODEL,
            )
    else:
        log.info("Semantic index skipped (--no-index)")

    # ── 9. Filter tasks ───────────────────────────────────────────────────────
    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]
        log.info("Running %d filtered task(s): %s", len(tasks), args.only)
    else:
        log.info("Running %d task(s)", len(tasks))

    # ── 10. Run tasks — refresh queue and pull main before each one ──────────
    completed_ids: set[str] = set()
    task_queue: list[dict] = list(tasks)
    results = []
    interrupted = False

    while task_queue and not interrupted:
        # Before picking the next task: re-sync from source and pull main branch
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
            # Fetch + reset base branch so each task starts from latest main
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
            interrupted = True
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
        avgs = " -> ".join(f"{a:.1f}" for a in r.get("avg_scores_per_cycle", []))
        score_part = f" | avg scores: {avgs}" if avgs else ""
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
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
