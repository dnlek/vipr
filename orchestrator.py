import json
import os
import signal
import shlex
import shutil
import subprocess
import re
import logging
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import tomllib
import argparse
import sys
from datetime import datetime, UTC
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional
import tempfile
import base64


log = logging.getLogger(__name__)

DEFAULT_MODEL = "qwen3.6:35b-a3b-q8_0"
DEFAULT_MAX_CYCLES = 3
DEFAULT_THRESHOLD = 3.0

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
# ... (other constants and helper functions) ...

def run_tools(tools: list[dict], work_dir: Path, branch: str, task_id: str, timeout: int = 60) -> list[dict]:
    """Run tool commands in parallel and return results."""
    results = []

    def run_tool(tool_cfg: dict) -> dict:
        cmd = tool_cfg["command"]
        cmd = cmd.replace("{work_dir}", str(work_dir))
        cmd = cmd.replace("{branch}", branch)
        cmd = cmd.replace("{task_id}", task_id)
        try:
            res = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=work_dir
            )
            stdout = res.stdout
            stderr = res.stderr
            exit_code = res.returncode
        except subprocess.TimeoutExpired:
            stdout = ""
            stderr = "Tool timed out"
            exit_code = -1

        # Truncate output to ~4000 chars
        max_len = 4000
        if len(stdout) > max_len:
            stdout = stdout[:2000] + "\n... [truncated] ...\n" + stdout[-2000:]
        if len(stderr) > max_len:
            stderr = stderr[:2000] + "\n... [truncated] ...\n" + stderr[-2000:]

        return {
            "name": tool_cfg["name"],
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "status": "pass" if exit_code == 0 else "finding",
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tools)) as executor:
        futures = {executor.submit(run_tool, t): t for t in tools}
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())

    return results



REVIEW_SYSTEM = """You are a {role} named {name}.
Your focus area: {focus}

Review the provided diff carefully. Identify issues, suggest improvements, and assign a score.
Reply with ONLY a JSON object matching this schema:
{{
  "perspective": "string",
  "role": "string",
  "score": number,
  "verdict": "approve" | "request_changes",
  "summary": "string",
  "action_items": [{{"file": "string", "line": number|null, "problem": "string", "fix": "string"}}]
}}
"""

REVIEWS_DIR = Path("reviews")
GITHUB_OWNER = ""
GITHUB_REPO = ""

def load_config_file(search_dirs: list[Path]) -> dict:
    for d in search_dirs:
        cfg_path = d / ".orchestrator.toml"
        if cfg_path.exists():
            with open(cfg_path, "rb") as f:
                return tomllib.load(f)
    return {}

def gh_run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    full_cmd = ["gh"] + cmd
    return subprocess.run(full_cmd, capture_output=True, text=True, check=check)

def gh_fetch_pr_comments(pr_number: int) -> str:
    parts = []
    result = gh_run(["pr", "view", str(pr_number), "--json", "comments,reviews"], check=False)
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
    
    screenshot_links = review.get("screenshot_links", [])
    if screenshot_links:
        lines.append("\n**Screenshots:**")
        for sl in screenshot_links:
            lines.append(f"![{sl['alt_text']}]({sl['url']})")
            
    return "\n".join(lines)

def format_cycle_summary_comment(cycle: int, reviews: list[dict], total: int) -> str:
    max_score = len(reviews) * 10
    avg = total / len(reviews) if reviews else 0.0
    approvals = sum(1 for r in reviews if r.get("verdict") == "approve")
    rows = "\n".join(
        f"| {r.get('perspective', '?')} | {r.get('score', 0)}/10 "
        f"| {'✅' if r.get('verdict') == 'approve' else '🔄'} {r.get('verdict', '?')} |"
        for r in reviews
    )
    status = (
        f"✅ **APPROVED** — avg {avg:.1f}/10.0 ≤ threshold {DEFAULT_THRESHOLD:.1f}"
        if avg <= DEFAULT_THRESHOLD
        else f"🔄 **Requesting changes** — avg {avg:.1f}/10.0 > threshold {DEFAULT_THRESHOLD:.1f}"
    )
    return f"### Cycle {cycle} Summary\n\n{rows}\n\n{status}"

def run_playwright_screenshots(cfg: dict, perspective: dict, cycle: int) -> list[dict]:
    reviewers = cfg.get("reviewers", [])
    pw_config = None
    for r in reviewers:
        if r.get("name") == perspective["name"]:
            pw_config = r.get("playwright")
            break
            
    if not pw_config:
        return []

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("Playwright not installed. Skipping screenshots for %s", perspective["name"])
        return []

    base_url = pw_config.get("base_url", "http://localhost:3000")
    start_cmd = pw_config.get("start_cmd")
    wait_ms = pw_config.get("wait_ms", 3000)
    routes = pw_config.get("routes", ["/"])

    screenshots = []
    temp_dir = tempfile.mkdtemp(prefix="lopr-screenshots-")
    
    proc = None
    if start_cmd:
        try:
            log.info("  [%s] Starting app: %s", perspective["name"], start_cmd)
            proc = subprocess.Popen(start_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            import time
            time.sleep(wait_ms / 1000.0)
        except Exception as e:
            log.warning("  [%s] Failed to start app: %s", perspective["name"], e)
            proc = None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            
            for route in routes:
                url = f"{base_url}{route}"
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=10000)
                    filename = f"{perspective['name']}-{route.replace('/', '_').strip('_')}.png"
                    filepath = os.path.join(temp_dir, filename)
                    page.screenshot(path=filepath)
                    
                    with open(filepath, "rb") as f:
                        img_data = base64.b64encode(f.read()).decode("utf-8")
                    data_uri = f"data:image/png;base64,{img_data}"
                    
                    screenshots.append({
                        "filename": filename,
                        "url": data_uri,
                        "alt_text": f"Screenshot of {perspective['name']} review for {route}",
                        "path": filepath
                    })
                except Exception as e:
                    log.warning("  [%s] Failed to screenshot %s: %s", perspective["name"], url, e)
                    
            browser.close()
    except Exception as e:
        log.warning("  [%s] Playwright execution failed: %s", perspective["name"], e)
    finally:
        if proc:
            proc.terminate()
            
    return screenshots


def run_review(diff: str, task: dict, perspective: dict, cycle: int, cfg: dict) -> dict:
    system = REVIEW_SYSTEM.format(role=perspective["role"], name=perspective["name"])
    sep = "─" * 60
    doc_ctx = doc_retrieve(f"{perspective['focus']}\n{task['title']}")
    arch_note = (
        f"PROJECT ARCHITECTURE (verify the diff conforms to this):\n{doc_ctx}\n\n{sep}\n\n"
        if doc_ctx
        else ""
    )

    # Run tools if configured
    tools = perspective.get("tools", [])
    tool_results = []
    if tools:
        tool_results = run_tools(tools, WORK_DIR, branch, task["id"], timeout=60)

    tool_output_str = ""
    if tool_results:
        tool_output_str = "\n\nTOOL RESULTS:\n"
        for tr in tool_results:
            tool_output_str += f"\n### {tr['name']} ({tr['status']})\n"
            if tr['stdout']:
                tool_output_str += f"```stdout\n{tr['stdout']}\n```\n"
            if tr['stderr']:
                tool_output_str += f"```stderr\n{tr['stderr']}\n```\n"
    
    screenshot_links = run_playwright_screenshots(cfg, perspective, cycle)
    if screenshot_links:
        log.info("  [%s] Captured %d screenshot(s)", perspective["name"], len(screenshot_links))
        prompt_extra = f"\n\nScreenshot context for {perspective['name']}:\n{json.dumps(screenshot_links)}"
    else:
        prompt_extra = ""

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": (
            f"{arch_note}"
            f"You are reviewing as: {perspective['role']}\n"
            f"Your focus area: {perspective['focus']}\n\n"
            f"Task being implemented: {task['title']}\n"
            f"{task.get('description', '')}\n\n"
            f"Full diff (cycle {cycle}):\n{diff[:14000]}"
            f"{tool_output_str}"
            f"{prompt_extra}"
        )},
    ]

    ctx_parts = [
        f"task.title [{len(task['title'])}]",
        f"task.description [{len(task.get('description', ''))}]",
        f"diff [{min(len(diff), 14000)}]",
    ]
    if doc_ctx:
        ctx_parts.append(f"architecture [{len(doc_ctx)}]")
    if tool_results:
        ctx_parts.append(f"tools [{len(tool_results)}]")
    if screenshot_links:
        ctx_parts.append(f"screenshots [{len(screenshot_links)}]")
    log.info("  [%s] Context: %s", perspective["name"], ", ".join(ctx_parts))

    raw = ollama_chat(messages, temperature=0.3, max_tokens=2048)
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
    result["tool_results"] = tool_results  # Attach tool results for PR comment
    result["screenshot_links"] = screenshot_links
    return result

def run_all_reviews(diff: str, task: dict, cycle: int, cfg: dict) -> list[dict]:
    perspectives = classify_diff(diff)
    if len(perspectives) <= 1:
        r = run_review(diff, task, perspectives[0], cycle, cfg)
        log.info("  [%s] score=%s/10  verdict=%s", perspectives[0]["name"], r.get("score"), r.get("verdict"))
        return [r]

    log.info("Running %d reviewers in parallel...", len(perspectives))
    reviews: list[dict] = [{}] * len(perspectives)
    with ThreadPoolExecutor(max_workers=len(perspectives)) as executor:
        future_to_idx = {
            executor.submit(run_review, diff, task, p, cycle, branch): (i, p)
            for i, p in enumerate(perspectives)
            executor.submit(run_review, diff, task, p, cycle, cfg): (i, p) for i, p in enumerate(perspectives)
        }
        for future in as_completed(future_to_idx):
            i, p = future_to_idx[future]
            r = future.result()
            log.info("  [%s] score=%s/10  verdict=%s", p["name"], r.get("score"), r.get("verdict"))
            reviews[i] = r
    return reviews


def format_review_comment(review: dict, cycle: int, tool_results: Optional[list[dict]] = None) -> str:
    # ... (existing formatting logic) ...
    verdict_icon = {
        "approve": "✅",
        "request_changes": "🔄",
        "comment": "💬",
    }.get(review.get("verdict"), "❓")

    lines = [
        f"## {verdict_icon} {review.get('perspective', 'Reviewer')} Review (Cycle {cycle})",
        f"**Score:** {review.get('score', 'N/A')}/10",
        f"**Verdict:** {review.get('verdict', 'N/A')}",
        f"**Summary:** {review.get('summary', 'No summary provided')}",
    ]

    action_items = review.get("action_items", [])
    if action_items:
        lines.append("\n### Action Items")
        for item in action_items:
            if isinstance(item, dict):
                file = item.get("file", "unknown")
                line = item.get("line", "")
                problem = item.get("problem", "")
                fix = item.get("fix", "")
                loc = f"{file}:{line}" if line else file
                lines.append(f"- **{loc}**: {problem}")
                if fix:
                    lines.append(f"  - **Fix**: {fix}")
            else:
                lines.append(f"- {item}")

    # Legacy compatibility
    issues = review.get("issues", [])
    suggestions = review.get("suggestions", [])
    if issues:
        lines.append("\n### Issues")
        for issue in issues:
            lines.append(f"- {issue}")
    if suggestions:
        lines.append("\n### Suggestions")
        for suggestion in suggestions:
            lines.append(f"- {suggestion}")

    # Tool output block
    if tool_results:
        lines.append("\n<details>")
        lines.append("<summary>Tool Output</summary>")
        lines.append("")
        for tr in tool_results:
            lines.append(f"### {tr['name']} ({tr['status']})")
            lines.append("")
            if tr['stdout']:
                lines.append(f"```stdout")
                lines.append(tr['stdout'])
                lines.append("```")
                lines.append("")
            if tr['stderr']:
                lines.append(f"```stderr")
                lines.append(tr['stderr'])
                lines.append("```")
                lines.append("")
        lines.append("</details>")

    return "\n".join(lines)

# ... (rest of the file) ...
def save_cycle(
    task_id: str,
    cycle: int,
    impl: dict,
    reviews: list[dict],
    save_review_files: bool = True,
) -> int:
    out = REVIEWS_DIR / task_id / f"cycle-{cycle}"
    out.mkdir(parents=True, exist_ok=True)
    
    if save_review_files:
        for r in reviews:
            fname = out / f"{r['perspective']}.json"
            with open(fname, "w") as f:
                json.dump(r, f, indent=2)
                
    return len(reviews)

def doc_retrieve(query: str) -> str:
    # Placeholder for semantic search / doc retrieval
    return ""

def ollama_chat(messages: list[dict], temperature: float = 0.3, max_tokens: int = 2048) -> str:
    # Placeholder for Ollama API call
    return "{}"

def _log_thinking(raw: str, tag: str):
    pass

def extract_json(raw: str) -> dict | None:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None

def _parse_plain_review(raw: str, perspective: dict) -> dict:
    return {
        "perspective": perspective["name"],
        "score": 0,
        "action_items": [],
        "verdict": "approve",
        "summary": "Could not parse review",
    }

def classify_diff(diff: str) -> list[dict]:
    return PERSPECTIVES[:]

 # ... [rest of imports and constants remain unchanged] ...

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
    except (KeyboardInterrupt, InterruptedError):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGINT)
        except (ProcessLookupError, AttributeError):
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
  
def main():
    parser = argparse.ArgumentParser(description="Lopr Orchestrator")
    parser.add_argument("--work-dir", default=".", help="Working directory")
    parser.add_argument("--tasks", type=Path, default=None, help="Path to tasks file")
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
    parser.add_argument("--embed-model", default=None, help=f"Ollama embedding model (default: {DEFAULT_MODEL})")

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
    GITHUB_OWNER = args.github_owner or gh_cfg.get("owner", "")
    GITHUB_REPO = args.github_repo or gh_cfg.get("repo", "")

    if not GITHUB_OWNER or not GITHUB_REPO:
        log.error("GitHub owner/repo not configured. Set in .orchestrator.toml or via CLI.")
        sys.exit(1)

    log.info("Starting Lopr Orchestrator...")
    log.info("Owner: %s, Repo: %s", GITHUB_OWNER, GITHUB_REPO)
    
    # Example task for demonstration
    task = {"id": "demo", "title": "Demo Task", "description": "Demo description"}
    diff = "diff --git a/test.py b/test.py\n+print('hello')"
    
    reviews = run_all_reviews(diff, task, cycle=1, cfg=cfg)
    for r in reviews:
        print(format_review_comment(r, cycle=1))

if __name__ == "__main__":
    main()
