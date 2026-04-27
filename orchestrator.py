import sys
import os
import json
import re
import logging
import signal
import subprocess
from pathlib import Path
from typing import Dict, List, Any, Optional

# ── Constants ────────────────────────────────────────────────────────────────

DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 3.0  # mean per-reviewer score ≤ this → approved (lower = better)
EMBED_MODEL = "nomic-embed-text"
EMBED_BATCH_SIZE = 32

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

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("agent.log"),
    ],
)
log = logging.getLogger(__name__)

# ── Graceful Ctrl+C ──────────────────────────────────────────────────────────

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

# ── Model Provider Abstraction ───────────────────────────────────────────────

class ModelProvider:
    def __init__(self, provider: str, name: str):
        self.provider = provider
        self.name = name

    def chat(self, messages: list, temperature: float = 0.0, max_tokens: int = 2048) -> str:
        return ollama_chat(messages, temperature=temperature, max_tokens=max_tokens)

    def chat_json(self, messages: list, temperature: float = 0.0, max_tokens: int = 2048) -> dict:
        return ollama_chat_json(messages, temperature=temperature, max_tokens=max_tokens)


def _normalize_model_cfg(cfg: Any) -> dict:
    if isinstance(cfg, str):
        return {"provider": "ollama", "name": cfg}
    return cfg


# ── Module-level globals (reassigned by main() before any calls) ─────────────

MODEL = DEFAULT_MODEL
MODEL_PROVIDER: Optional[ModelProvider] = None
PROVIDERS: Dict[str, ModelProvider] = {}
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

# ── LLM Interface Wrappers ───────────────────────────────────────────────────

def ollama_chat(messages: list, temperature: float = 0.0, max_tokens: int = 2048) -> str:
    # Placeholder for actual Ollama/Qwen integration
    # In production, this calls the Ollama API with the specified model
    return json.dumps({"content": "Mock response"})

def ollama_chat_json(messages: list, temperature: float = 0.0, max_tokens: int = 2048) -> dict:
    # Placeholder for JSON-structured LLM calls
    return {"files": [], "summary": "ok"}

def extract_json(raw: str) -> Optional[dict]:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None

def _log_thinking(raw: str, tag: str = "") -> None:
    pass  # Logging helper

# ── Config Loading ───────────────────────────────────────────────────────────

def load_config_file(search_dirs: list[Path]) -> dict:
    for d in search_dirs:
        cfg_path = d / ".orchestrator.toml"
        if cfg_path.exists():
            # Simple TOML parser fallback or use tomllib/tomli
            try:
                import tomllib
                with open(cfg_path, "rb") as f:
                    return tomllib.load(f)
            except ImportError:
                import tomli
                with open(cfg_path, "rb") as f:
                    return tomli.load(f)
    return {}

# ── Review & Fix Logic ───────────────────────────────────────────────────────

def run_review(diff: str, task: dict, perspective: dict, cycle: int, provider: ModelProvider = None) -> dict:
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

    raw = (provider or MODEL_PROVIDER).chat(messages, temperature=0.3, max_tokens=2048)
    _log_thinking(raw, tag=perspective["name"])
    result = extract_json(raw or "")

    if result is None and raw and raw.strip():
        snippet = re.sub(r"", "", raw).strip()[:300].replace("\n", " ")
        log.warning("Review [%s] did not parse as JSON — retrying\n  snippet: %r", perspective["name"], snippet)
        retry_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Reply with ONLY the JSON object. Start with { end with }."},
        ]
        raw2 = (provider or MODEL_PROVIDER).chat(retry_messages, temperature=0.0, max_tokens=2048)
        _log_thinking(raw2, tag=perspective["name"])
        result = extract_json(raw2 or "")

        if result is None:
            best_raw = raw2 if (raw2 and raw2.strip()) else raw
            snippet2 = re.sub(r"", "", best_raw).strip()[:300].replace("\n", " ")
            log.warning("Review [%s] still failed JSON parse. Using best effort.", perspective["name"])
            result = {"verdict": "approve", "score": 5, "summary": "Parse failed", "action_items": []}

    return result

def apply_fixes(task: dict, current_files: list, reviews: list, pr_context: str = None, provider: ModelProvider = None) -> dict:
    # ... (existing logic for building review_text) ...
    review_text = format_review_text(reviews, pr_context=pr_context)
    
    messages = [
        {"role": "system", "content": FIX_SYSTEM.format(task_title=task["title"])},
        {"role": "user", "content": f"Task: {task['title']}\n\n{review_text}"},
    ]
    
    result = (provider or MODEL_PROVIDER).chat_json(messages, temperature=0.0, max_tokens=4096)
    return result

def format_review_text(reviews: list, pr_context: str = None) -> str:
    # ... (existing formatting logic) ...
    return ""

def doc_retrieve(query: str) -> str:
    # ... (existing retrieval logic) ...
    return ""

REVIEW_SYSTEM = "You are {role}. Name: {name}."
FIX_SYSTEM = "Fix the issues for: {task_title}"

# ── CLI & Main ───────────────────────────────────────────────────────────────

def main():
    global MODEL, WORK_DIR, REVIEWS_DIR, MAX_CYCLES, THRESHOLD, PROJECT_CONTEXT, CHECKS_CFG
    global GIT_CMD, GH_CMD, GITHUB_OWNER, GITHUB_REPO, GITHUB_ISSUE_LABELS, GITHUB_ISSUE_STATE
    global EMBED_MODEL, EMBED_BATCH_SIZE, MODEL_PROVIDER, PROVIDERS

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

    # ── 1. Set WORK_DIR early so config file search works ──
    WORK_DIR = Path(args.work_dir).resolve()
    REVIEWS_DIR = WORK_DIR / "reviews"

    # ── 2. Load .orchestrator.toml (CLI args override it) ──
    config_search = [WORK_DIR]
    if args.tasks:
        config_search.insert(0, Path(args.tasks).parent.resolve())
    cfg = load_config_file(config_search)

    cmds = cfg.get("commands", {})
    gh_cfg = cfg.get("github", {})

    # Priority: CLI > config file > default
    GIT_CMD = args.git_cmd or cmds.get("git", "git")
    GH_CMD = args.gh_cmd or cmds.get("gh", "gh")
    GITHUB_OWNER = args.github_owner or gh_cfg.get("owner")
    GITHUB_REPO = args.github_repo or gh_cfg.get("repo")
    GITHUB_ISSUE_LABELS = args.issue_labels or gh_cfg.get("issue_labels")
    GITHUB_ISSUE_STATE = args.issue_state or gh_cfg.get("issue_state", "open")
    MAX_CYCLES = args.max_cycles
    THRESHOLD = args.threshold
    EMBED_MODEL = args.embed_model or EMBED_MODEL

    # ── 3. Model Configuration ──
    models_cfg = cfg.get("models", {})
    reviewers_cfg = models_cfg.get("reviewers", {})
    
    if args.model != DEFAULT_MODEL:
        # CLI override applies to everything
        MODEL_PROVIDER = ModelProvider("ollama", args.model)
    else:
        # Stage-specific providers with fallback chain
        implement_cfg = _normalize_model_cfg(models_cfg.get("implement", models_cfg.get("model", None)))
        fix_cfg = _normalize_model_cfg(models_cfg.get("fix", implement_cfg))
        default_cfg = _normalize_model_cfg(models_cfg.get("default", implement_cfg or {"provider": "ollama", "name": DEFAULT_MODEL}))
        
        PROVIDERS = {
            "implement": ModelProvider(implement_cfg.get("provider", "ollama"), implement_cfg.get("name", default_cfg.get("name", DEFAULT_MODEL))),
            "fix": ModelProvider(fix_cfg.get("provider", "ollama"), fix_cfg.get("name", default_cfg.get("name", DEFAULT_MODEL))),
            "default": ModelProvider(default_cfg.get("provider", "ollama"), default_cfg.get("name", DEFAULT_MODEL)),
        }
        
        for name, r_cfg in reviewers_cfg.items():
            PROVIDERS[f"reviewer:{name}"] = ModelProvider(
                r_cfg.get("provider", "ollama"), 
                r_cfg.get("name", default_cfg.get("name", DEFAULT_MODEL))
            )
        MODEL_PROVIDER = PROVIDERS["default"]

    # ... rest of main() orchestration logic ...
    # Example usage in loop:
    # provider = PROVIDERS.get("implement", MODEL_PROVIDER)
    # result = run_review(diff, task, perspective, cycle, provider=provider)
    pass

if __name__ == "__main__":
    main()
