import logging
import tomllib
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_EMBED_MODEL = "nomic-embed-text"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 3.0
OLLAMA_URL = "http://localhost:11434"
DOC_FILES = ["ARCHITECTURE.md", "MANIFESTO.md", "CONTRIBUTING.md", "DECISIONS.md", "README.md"]

# LLM: ollama | openai | anthropic | google (aliases gpt, claude, gemini — see providers pkg)
DEFAULT_LLM_PROVIDER = "ollama"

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
            "aligns with the task description and project architecture"
        ),
    },
]

REVIEW_SYSTEM = """You are a {role} named {name}.
Your focus area: {focus}

Review the provided diff carefully. Identify issues, suggest improvements, and assign a score.
Reply with ONLY a JSON object matching this schema:
{{
    "perspective": "{name}",
    "role": "string",
    "score": number,
    "verdict": "approve" | "request_changes",
    "summary": "string",
    "action_items": [{{"file": "string", "line": number|null, "problem": "string", \
"fix": "string"}}]
}}
The "perspective" value MUST be exactly "{name}" (the reviewer id), not a job title or role label.
"""

# Mutable globals set by main() at startup
WORK_DIR: Path = Path()
REVIEWS_DIR: Path = Path("reviews")
GH_CMD: str = "gh"
GIT_CMD: str = "git"
GITHUB_OWNER: str = ""
GITHUB_REPO: str = ""
GITHUB_ISSUE_LABELS: list[str] = []
GITHUB_ISSUE_STATE: str = "open"
MODEL: str = DEFAULT_MODEL
LLM_PROVIDER: str = DEFAULT_LLM_PROVIDER
# From ~/.config/vipr/config.toml + .vipr.toml [llm.api_keys]
# keys: openai, anthropic, google (optional ollama)
LLM_API_KEYS: dict[str, str] = {}
# [llm.roles.<name>] with optional provider + model;
# roles: planner, implement, review, ask, fix, tool_fix, edit, vision
LLM_ROLE_OVERRIDES: dict[str, dict[str, str]] = {}
EMBED_PROVIDER: str = "ollama"
EMBED_MODEL: str = DEFAULT_EMBED_MODEL
MAX_CYCLES: int = DEFAULT_MAX_CYCLES
THRESHOLD: float = DEFAULT_THRESHOLD
PROJECT_CONTEXT: str = ""
_shutdown: bool = False

# Tools that run after each cycle; failures are fed back as hard data for LLM fixes.
# Each entry: {"name": str, "command": str, "timeout": int (optional, default 60)}
# Commands support {work_dir}, {branch}, {task_id} substitutions.
CYCLE_TOOLS: list[dict] = []
# TOML `[[reviewers]]` (playwright) and `[review]` sections, merged into run_review cfg
REVIEW_TOML: dict = {}
MAX_TOOL_FIX_ATTEMPTS: int = 2

# Planning pass before implementation
PLAN_ENABLED: bool = True
# Review planning pass (set from OrchestratorCliConfig.review_plan in run_orchestrator)
REVIEW_PLAN_ENABLED: bool = False
# Model used for planning; empty string means fall back to MODEL
PLAN_MODEL: str = ""
# Set when PLAN_MODEL / --plan-model uses ``provider:model`` (planner-only backend)
PLAN_LLM_PROVIDER: str = ""

# Agentic tool-use loop (ReAct style) — opt-in
AGENT_TOOLS_ENABLED: bool = True
AGENT_MAX_ROUNDS: int = 32
# Token budgets for the loop's history: cap per tool output; compact old rounds past the budget.
AGENT_TOOL_OUTPUT_TOKENS: int = 2000
AGENT_CONTEXT_BUDGET: int = 24000
# Repo map appended once to the agent system message, cut to this many tokens.
AGENT_REPO_MAP_TOKENS: int = 1500
AGENT_KEEP_ROUNDS: int = 2
# Stop ReAct loops that repeat the same tool+args (e.g. re-reading one file forever).
AGENT_DUPLICATE_TOOL_STREAK_WARN: int = 3
AGENT_DUPLICATE_TOOL_STREAK_ABORT: int = 8
# Allow LLM to run arbitrary shell commands (gated separately for safety)
AGENT_ALLOW_RUN_COMMAND: bool = False

# Edit granularity: split edits whose search block exceeds this many lines.
# Set to 0 to disable splitting.
MAX_EDIT_SEARCH_LINES: int = 15

# Repo map: max paths after reference sort (before _MAP_CHAR_LIMIT trim).
MAX_REPO_MAP_FILES: int = 80

GIT_ENABLED: bool = True
GH_ENABLED: bool = True


def harness_route() -> bool:
    """`[harness] route` from the user and repo config; default false."""
    return bool(load_config_file([Path.cwd()]).get("harness", {}).get("route", False))


def harness_ab() -> dict[str, float]:
    """`[harness] ab = {knowledge = 0.5, route = 0.5}`: share of tasks in arm `a` (feature on)."""
    ab = load_config_file([Path.cwd()]).get("harness", {}).get("ab", {})
    return {k: float(v) for k, v in ab.items()} if isinstance(ab, dict) else {}


def harness_learn() -> dict:
    """`[harness.learn]`: `approve` (string for all types, or table per type), trial settings."""
    raw = load_config_file([Path.cwd()]).get("harness", {}).get("learn", {})
    raw = raw if isinstance(raw, dict) else {}
    approve = {"exemplar": "auto", "rule": "ask"}
    ap = raw.get("approve")
    if isinstance(ap, str):
        approve = dict.fromkeys(approve, ap)
    elif isinstance(ap, dict):
        approve.update({str(k): str(v) for k, v in ap.items()})
    return {
        "approve": approve,
        "trial_share": float(raw.get("trial_share", 0.2)),
        "trial_min": int(raw.get("trial_min", 20)),
        "expire_days": int(raw.get("expire_days", 60)),
    }


def user_vipr_config_path() -> Path:
    """Global defaults: ``~/.config/vipr/config.toml`` (optional)."""
    return Path.home() / ".config" / "vipr" / "config.toml"


def _deep_merge_dict(base: dict, overlay: dict) -> dict:
    """Merge *overlay* into *base*; nested tables merge, scalars and lists are replaced."""
    out = dict(base)
    for key, val in overlay.items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _deep_merge_dict(out[key], val)
        else:
            out[key] = val
    return out


def load_config_file(search_dirs: list[Path]) -> dict:
    """
    Load and merge TOML config: user file first, then each ``.vipr.toml`` under *search_dirs*.

    Order: ``~/.config/vipr/config.toml`` (if present), then each ``search_dirs`` entry in order
    (later paths override earlier keys at the same nesting level).
    """
    merged: dict = {}
    user_path = user_vipr_config_path()
    if user_path.is_file():
        try:
            with user_path.open("rb") as f:
                merged = tomllib.load(f)
            log.info("Loaded user vipr config: %s", user_path)
        except OSError as exc:
            log.warning("Could not read user vipr config %s: %s", user_path, exc)
        except tomllib.TOMLDecodeError:
            log.warning("Invalid TOML in user vipr config %s", user_path, exc_info=True)
            merged = {}

    for d in search_dirs:
        cfg_path = Path(d).resolve() / ".vipr.toml"
        if not cfg_path.is_file():
            continue
        try:
            with cfg_path.open("rb") as f:
                repo_cfg = tomllib.load(f)
            merged = _deep_merge_dict(merged, repo_cfg)
            log.info("Loaded repo vipr config: %s", cfg_path)
        except OSError as exc:
            log.warning("Could not read repo vipr config %s: %s", cfg_path, exc)
        except tomllib.TOMLDecodeError:
            log.warning("Invalid TOML in repo vipr config %s", cfg_path, exc_info=True)

    return merged
