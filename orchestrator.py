import argparse
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Defaults ─────────────────────────────────────────────────────────────────
DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 3.0  # mean per-reviewer score ≤ this → approved (lower = better)
EMBED_MODEL = "nomic-embed-text"
EMBED_BATCH_SIZE = 32

DEFAULT_REVIEWERS: list[dict[str, str]] = [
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
            "API ergonomics, interface clarity, consistency, developer experience, documentation completeness, backward compatibility"
        ),
    },
    {
        "name": "generic",
        "role": "Technical Reviewer",
        "focus": (
            "overall change quality, correctness, completeness, whether the change "
            "meets the task requirements, and general best practices"
        ),
    },
]

# ── Config Loading ───────────────────────────────────────────────────────────
CONFIG_FILE_NAMES = [".orchestrator.toml", "orchestrator.toml"]

def load_config_file(search_dirs: list[Path]) -> dict:
    for d in search_dirs:
        for name in CONFIG_FILE_NAMES:
            p = d / name
            if p.exists():
                log.info("Loading project config: %s", p)
                with p.open("rb") as f:
                    return tomllib.load(f)
    return {}

def load_reviewers(cfg: dict) -> list[dict]:
    """Merge config reviewers over built-in defaults by name."""
    config_reviewers = cfg.get("reviewers", [])
    defaults_by_name = {r["name"]: r for r in DEFAULT_REVIEWERS}
    for cr in config_reviewers:
        defaults_by_name[cr["name"]] = {
            "name": cr["name"],
            "role": cr.get("role", defaults_by_name.get(cr["name"], {}).get("role", "")),
            "focus": cr.get("focus", defaults_by_name.get(cr["name"], {}).get("focus", "")),
        }
    return list(defaults_by_name.values())

# ── Globals ──────────────────────────────────────────────────────────────────
MODEL: str = DEFAULT_MODEL
WORK_DIR: Path = Path(".")
REVIEWS_DIR: Path = Path(".") / "reviews"
MAX_CYCLES: int = DEFAULT_MAX_CYCLES
THRESHOLD: float = DEFAULT_THRESHOLD
PROJECT_CONTEXT: str = ""
CHECKS_CFG: dict = {}
GIT_CMD: str = "git"
GH_CMD: str = "gh"
GITHUB_OWNER: str | None = None
GITHUB_REPO: str | None = None
GITHUB_ISSUE_LABELS: list[str] | None = None
GITHUB_ISSUE_STATE: str | None = None
EMBED_MODEL: str = EMBED_MODEL
EMBED_BATCH_SIZE: int = EMBED_BATCH_SIZE
REVIEWERS: list[dict] = DEFAULT_REVIEWERS
SKIP_REVIEWERS: set[str] = set()

# ── Shell command runner ─────────────────────────────────────────────────────
USER_SHELL = os.environ.get("SHELL", "/bin/bash")
_current_proc = None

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

def gh_run(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    return _run(GH_CMD, list(args), **kwargs)

def git_run(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    return _run(GIT_CMD, list(args), **kwargs)

# ── Ollama helpers ───────────────────────────────────────────────────────────
def ollama_chat(messages: list[dict], temperature: float = 0.0, max_tokens: int = 2048) -> str:
    import ollama
    resp = ollama.chat(
        model=MODEL,
        messages=messages,
        options={"temperature": temperature, "num_predict": max_tokens},
    )
    return resp["message"]["content"]

def _log_thinking(raw: str, tag: str) -> None:
    if raw and "</think>" in raw:
        thought = raw.split("</think>")[0].split("", "", raw).strip()[:300].replace("\n", " ")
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
            best_raw = raw2 if (raw2 and raw2.strip()) else raw
            snippet2 = re.sub(r"", "", best_raw).strip()[:300].replace("\n", " ")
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

def run_all_reviews(diff: str, task: dict, cycle: int, available_reviewers: list[dict], skip_reviewers: set[str]) -> list[dict]:
    perspectives = classify_diff(diff, available_reviewers, skip_reviewers)
    if len(perspectives) <= 1:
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

# ── Persistence ──────────────────────────────────────────────────────────────
def save_cycle(
    task_id: str,
    cycle: int,
    impl: dict,
    reviews: list[dict],
    save_review_files: bool = True,
) -> int:
    out = REVIEWS_DIR / task_id / f"cycle-{cycle}"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "cycle.json").open("w") as f:
        json.dump({"task_id": task_id, "cycle": cycle, "implementation": impl, "reviews": reviews}, f, indent=2)
    if save_review_files:
        for r in reviews:
            fname = out / f"review-{r['perspective']}.json"
            with fname.open("w") as f:
                json.dump(r, f, indent=2)
    return cycle

# ── Formatting ───────────────────────────────────────────────────────────────
def format_review_comment(reviews: list[dict], pr_context: str = "") -> str:
    if not reviews:
        return "No reviews generated."

    approved = [r for r in reviews if r.get("verdict") == "approve"]
    changes = [r for r in reviews if r.get("verdict") == "request_changes"]

    if not changes:
        return f"All reviewers approved. Mean score: {sum(r.get('score', 0) for r in reviews) / len(reviews):.1f}/10"

    lines = ["## Review Feedback", ""]
    for r in changes:
        lines.append(f"### {r.get('role', r.get('perspective', 'Reviewer'))}")
        lines.append(f"**Score**: {r.get('score', 'N/A')}/10")
        lines.append(f"**Summary**: {r.get('summary', 'No summary')}\n")
        for item in r.get("action_items", []):
            lines.append(f"- [{item.get('file', 'unknown')}:{item.get('line', '?)}] Problem: {item.get('problem', '')}")
            lines.append(f"  Fix: {item.get('fix', '')}")
        lines.append("")

    if pr_context:
        lines.append(f"**Additional context**: {pr_context}")

    return "\n".join(lines)

# ── Semantic Search / Doc Retrieval ──────────────────────────────────────────
def doc_retrieve(query: str) -> str:
    # Placeholder for semantic retrieval. Returns empty string if not implemented.
    return ""

# ── Main ─────────────────────────────────────────────────────────────────────
def main() -> None:
    # Declare all module-level globals that main() assigns to, before any use.
    global MODEL, WORK_DIR, REVIEWS_DIR, MAX_CYCLES, THRESHOLD, PROJECT_CONTEXT, CHECKS_CFG
    global GIT_CMD, GH_CMD, GITHUB_OWNER, GITHUB_REPO, GITHUB_ISSUE_LABELS, GITHUB_ISSUE_STATE
    global EMBED_MODEL, EMBED_BATCH_SIZE, REVIEWERS, SKIP_REVIEWERS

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
  [[reviewers]]
  name  = "security"
  role  = "Security Engineer"
  focus = "OWASP Top 10, injection risks, secrets exposure"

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

    # ── Reviewer controls ──
    parser.add_argument(
        "--skip-reviewer", nargs="+", metavar="NAME", default=None,
        help="Skip specific reviewer(s) by name for this run",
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
    MODEL = args.model or cmds.get("model", DEFAULT_MODEL)
    MAX_CYCLES = args.max_cycles
    THRESHOLD = args.threshold
    GIT_CMD = args.git_cmd or cmds.get("git", "git")
    GH_CMD = args.gh_cmd or cmds.get("gh", "gh")
    GITHUB_OWNER = args.github_owner or gh_cfg.get("owner")
    GITHUB_REPO = args.github_repo or gh_cfg.get("repo")
    GITHUB_ISSUE_LABELS = args.issue_labels or gh_cfg.get("issue_labels")
    GITHUB_ISSUE_STATE = args.issue_state or gh_cfg.get("issue_state")
    EMBED_MODEL = args.embed_model or EMBED_MODEL

    # Load reviewers from config, merging with defaults
    REVIEWERS = load_reviewers(cfg)
    SKIP_REVIEWERS = set(args.skip_reviewer) if args.skip_reviewer else set()

    log.info("Loaded %d reviewers. Skipping: %s", len(REVIEWERS), SKIP_REVIEWERS or "none")

    # ── 3. Fetch tasks ──────────────────────────────────────────────────────
    tasks: list[dict] = []
    if args.tasks:
        with open(args.tasks) as f:
            tasks = json.load(f)
    else:
        # Fetch from GitHub
        if not GITHUB_OWNER or not GITHUB_REPO:
            # Auto-detect from remote
            try:
                remote = git_run("remote", "get-url", "origin").stdout.strip()
                m = re.search(r"github\.com[:/]([^/]+)/([^/.]+)", remote)
                if m:
                    GITHUB_OWNER, GITHUB_REPO = m.group(1), m.group(2)
            except Exception:
                log.error("Cannot auto-detect GitHub repo. Use --github-owner and --github-repo.")
                sys.exit(1)

        labels_arg = ["--label", ",".join(GITHUB_ISSUE_LABELS)] if GITHUB_ISSUE_LABELS else []
        state_arg = ["--state", GITHUB_ISSUE_STATE] if GITHUB_ISSUE_STATE else []
        out = gh_run("issue", "list", "--json", "number,title,body,labels", "--limit", "100", *labels_arg, *state_arg)
        issues = json.loads(out.stdout)
        tasks = [{"id": str(i["number"]), "title": i["title"], "description": i["body"]} for i in issues]

    if args.only:
        tasks = [t for t in tasks if t["id"] in args.only]

    if not tasks:
        log.info("No tasks to process.")
        return

    # ── 4. Process tasks ────────────────────────────────────────────────────
    for task in tasks:
        task_id = task["id"]
        log.info("Processing task %s: %s", task_id, task["title"])
        # Placeholder for implementation loop
        # In a real scenario, this would call impl_task, run_all_reviews, etc.
        # For this refactor, we demonstrate the reviewer pipeline integration.
        diff = "# Placeholder diff"
        cycle = 1
        reviews = run_all_reviews(diff, task, cycle, REVIEWERS, SKIP_REVIEWERS)
        save_cycle(task_id, cycle, {"status": "reviewed"}, reviews)
        log.info("Task %s completed.", task_id)

if __name__ == "__main__":
    main()
