import json
import logging
import re
import subprocess
from pathlib import Path

from . import config
from .executor import _run

log = logging.getLogger(__name__)


def gh_run(
    cmd: list[str], check: bool = True, cwd: str | None = None
) -> subprocess.CompletedProcess:
    return _run(config.GH_CMD, cmd, cwd=Path(cwd) if cwd else None, check=check)


def detect_github_owner_repo(work_dir: str) -> tuple[str, str]:
    result = gh_run(["repo", "view", "--json", "owner,name"], check=False, cwd=work_dir)
    if result.returncode != 0:
        return "", ""
    data = json.loads(result.stdout or "{}")
    owner = data.get("owner", {}).get("login", "")
    name = data.get("name", "")
    return owner, name


def github_configured() -> bool:
    return bool(config.GITHUB_OWNER and config.GITHUB_REPO)


def fetch_github_issues(
    labels: list[str] | None = None,
    state: str = "open",
) -> list[dict]:
    args = [
        "issue", "list",
        "--json", "number,title,body,labels",
        "--state", state,
        "--limit", "100",
    ]
    if config.GITHUB_OWNER and config.GITHUB_REPO:
        args += ["--repo", f"{config.GITHUB_OWNER}/{config.GITHUB_REPO}"]
    if labels:
        for label in labels:
            args += ["--label", label]

    log.info(
        "Fetching GitHub issues (repo=%s/%s state=%s labels=%s)...",
        config.GITHUB_OWNER or "auto", config.GITHUB_REPO or "auto", state, labels or [],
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


def gh_push_branch(branch: str, force: bool = False) -> None:
    if force:
        log.info("Force-pushing branch %s to origin...", branch)
        _run(
            config.GIT_CMD,
            ["push", "--force-with-lease", "-u", "origin", branch],
            cwd=config.WORK_DIR,
        )
    else:
        log.info("Pushing branch %s to origin...", branch)
        _run(config.GIT_CMD, ["push", "-u", "origin", branch], cwd=config.WORK_DIR)


def gh_create_or_get_pr(branch: str, base_branch: str, task: dict) -> tuple[int, str]:
    repo_flag = ["--repo", f"{config.GITHUB_OWNER}/{config.GITHUB_REPO}"]

    existing = gh_run(
        ["pr", "list", "--head", branch, "--json", "number,url", "--limit", "1", *repo_flag],
        check=False,
    )
    if existing.returncode == 0:
        prs = json.loads(existing.stdout or "[]")
        if prs:
            log.info("Found existing PR #%d: %s", prs[0]["number"], prs[0]["url"])
            return prs[0]["number"], prs[0]["url"]

    issue_num = task.get("_github_issue_number")
    close_ref = f"\n\nCloses #{issue_num}" if issue_num else ""
    body = (
        f"{task.get('description', task['title'])}"
        f"{close_ref}\n\n"
        f"---\n*Automated by VIPR orchestrator — model: {config.MODEL}*"
    )

    result = gh_run(
        [
            "pr", "create",
            "--title", task["title"],
            "--body", body,
            "--base", base_branch,
            "--head", branch,
            *repo_flag,
        ]
    )
    pr_url = result.stdout.strip()
    log.info("Created PR: %s", pr_url)

    m = re.search(r"/pull/(\d+)", pr_url)
    if not m:
        raise RuntimeError(f"Could not parse PR number from: {pr_url}")
    return int(m.group(1)), pr_url


def gh_post_comment(pr_number: int, body: str) -> None:
    repo_flag = ["--repo", f"{config.GITHUB_OWNER}/{config.GITHUB_REPO}"]
    gh_run(["pr", "comment", str(pr_number), "--body", body, *repo_flag])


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


# Patterns that identify vipr-generated bot comments (not human feedback)
_VIPR_BOT_MARKERS = [
    "**Score:**",
    "**Verdict:**",
    "Automated by VIPR orchestrator",
    "### Cycle ",
    "## ✅ PR Approved",
    "## ⚠️ Max cycles reached",
    "Avg score:",
    "All review cycle",
    "Manual review required",
]


def find_open_vipr_prs() -> list[dict]:
    """Return open PRs whose head branch was created by vipr (starts with 'task/')."""
    if not github_configured():
        return []
    repo_flag = ["--repo", f"{config.GITHUB_OWNER}/{config.GITHUB_REPO}"]
    result = gh_run(
        [
            "pr", "list",
            "--json", "number,title,headRefName,baseRefName,url,body",
            "--state", "open",
            "--limit", "50",
            *repo_flag,
        ],
        check=False,
    )
    if result.returncode != 0:
        return []
    prs = json.loads(result.stdout or "[]")
    return [p for p in prs if p.get("headRefName", "").startswith("task/")]


def gh_fetch_human_comments(pr_number: int) -> str:
    """
    Fetch PR comments, filtering out vipr-generated bot content.
    Returns only genuine human feedback as a combined string.
    """
    all_text = gh_fetch_pr_comments(pr_number)
    if not all_text:
        return ""
    parts = all_text.split("\n\n---\n\n")
    human_parts = [
        p for p in parts
        if not any(marker in p for marker in _VIPR_BOT_MARKERS)
    ]
    return "\n\n---\n\n".join(human_parts)


def gh_merge_pr(pr_number: int) -> bool:
    """Squash-merge a PR and delete its head branch. Returns True on success."""
    repo_flag = ["--repo", f"{config.GITHUB_OWNER}/{config.GITHUB_REPO}"]
    result = gh_run(
        ["pr", "merge", str(pr_number), "--squash", "--delete-branch", *repo_flag],
        check=False,
    )
    if result.returncode != 0:
        log.warning("gh pr merge #%d failed: %s", pr_number, result.stderr.strip())
        return False
    log.info("Merged PR #%d", pr_number)
    return True


def format_review_comment(
    review: dict, cycle: int, tool_results: list[dict] | None = None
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
        else (
            f"🔄 **Requesting changes** — avg {avg:.1f}/10.0 > "
            f"threshold {config.DEFAULT_THRESHOLD:.1f}"
        )
    )
    return f"### Cycle {cycle} Summary\n\n{rows}\n\n{status}"
