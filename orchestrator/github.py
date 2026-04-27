import json
import logging
import subprocess
from pathlib import Path
from typing import Optional

from . import config
from .executor import _run

log = logging.getLogger(__name__)


def gh_run(cmd: list[str], check: bool = True, cwd: Optional[str] = None) -> subprocess.CompletedProcess:
    return _run(config.GH_CMD, cmd, cwd=Path(cwd) if cwd else None, check=check)


def detect_github_owner_repo(work_dir: str) -> tuple[str, str]:
    result = gh_run(["repo", "view", "--json", "owner,name"], check=False, cwd=work_dir)
    if result.returncode != 0:
        return "", ""
    data = json.loads(result.stdout or "{}")
    owner = data.get("owner", {}).get("login", "")
    name = data.get("name", "")
    return owner, name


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
        log.info(
            "  PR #%d — %d timeline comment(s), %d review body/bodies",
            pr_number, n_comments, n_reviews,
        )
    else:
        log.warning("  PR #%d — gh pr view failed (rc=%d)", pr_number, result.returncode)

    api_result = gh_run(
        ["api", f"repos/{config.GITHUB_OWNER}/{config.GITHUB_REPO}/pulls/{pr_number}/comments"],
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
        log.warning(
            "  PR #%d — gh api inline comments failed (rc=%d)", pr_number, api_result.returncode
        )

    if not parts:
        log.info("  PR #%d — no comments fetched", pr_number)
        return ""
    log.info("  PR #%d — fetched %d comment(s)", pr_number, len(parts))
    return "\n\n---\n\n".join(parts)


def format_review_comment(
    review: dict, cycle: int, tool_results: Optional[list[dict]] = None
) -> str:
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

    screenshot_links = review.get("screenshot_links", [])
    if screenshot_links:
        lines.append("\n### Screenshots")
        for sl in screenshot_links:
            lines.append(f"![{sl['alt_text']}]({sl['url']})")

    effective_tools = tool_results if tool_results is not None else review.get("tool_results", [])
    if effective_tools:
        lines.append("\n<details>")
        lines.append("<summary>Tool Output</summary>")
        lines.append("")
        for tr in effective_tools:
            lines.append(f"### {tr['name']} ({tr['status']})")
            lines.append("")
            if tr["stdout"]:
                lines.append("```stdout")
                lines.append(tr["stdout"])
                lines.append("```")
                lines.append("")
            if tr["stderr"]:
                lines.append("```stderr")
                lines.append(tr["stderr"])
                lines.append("```")
                lines.append("")
        lines.append("</details>")

    return "\n".join(lines)


def format_cycle_summary_comment(cycle: int, reviews: list[dict], total: int) -> str:
    avg = total / len(reviews) if reviews else 0.0
    rows = "\n".join(
        f"| {r.get('perspective', '?')} | {r.get('score', 0)}/10 "
        f"| {'✅' if r.get('verdict') == 'approve' else '🔄'} {r.get('verdict', '?')} |"
        for r in reviews
    )
    status = (
        f"✅ **APPROVED** — avg {avg:.1f}/10.0 ≤ threshold {config.DEFAULT_THRESHOLD:.1f}"
        if avg <= config.DEFAULT_THRESHOLD
        else f"🔄 **Requesting changes** — avg {avg:.1f}/10.0 > threshold {config.DEFAULT_THRESHOLD:.1f}"
    )
    return f"### Cycle {cycle} Summary\n\n{rows}\n\n{status}"
