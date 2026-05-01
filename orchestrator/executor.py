import ast
import concurrent.futures
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

from . import config

log = logging.getLogger(__name__)


def _is_lint_tool(tool_cfg: dict) -> bool:
    return (tool_cfg.get("type") or "").lower() == "lint" or "lint" in (
        tool_cfg.get("name") or ""
    ).lower()

USER_SHELL = os.environ.get("SHELL", "/bin/bash")
_current_proc: subprocess.Popen | None = None


def run_tools(
    tools: list[dict], work_dir: Path, branch: str, task_id: str, timeout: int = 60
) -> list[dict]:
    """Run tool commands in parallel and return results."""
    results = []

    def run_tool(tool_cfg: dict) -> dict:
        cmd = tool_cfg["command"]
        cmd = cmd.replace("{work_dir}", str(work_dir))
        cmd = cmd.replace("{branch}", branch)
        cmd = cmd.replace("{task_id}", task_id)
        tool_timeout = tool_cfg.get("timeout", timeout)
        try:
            res = subprocess.run(
                cmd, shell=True, capture_output=True, text=True, timeout=tool_timeout, cwd=work_dir
            )
            stdout = res.stdout
            stderr = res.stderr
            exit_code = res.returncode
        except subprocess.TimeoutExpired:
            stdout = ""
            stderr = "Tool timed out"
            exit_code = -1

        if _is_lint_tool(tool_cfg):
            from .tools.summarize import compact_linter_stdout

            stdout = compact_linter_stdout(
                stdout or "",
                tool_name=tool_cfg.get("name", ""),
                tool_type=tool_cfg.get("type", ""),
            )
            max_len = 12000
        else:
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

    for r in results:
        if r.get("exit_code", 0) != 0:
            log.warning(
                "run_tools: %r failed (exit %s)\nstdout:\n%s\nstderr:\n%s",
                r.get("name", "?"),
                r.get("exit_code"),
                r.get("stdout") or "(empty)",
                r.get("stderr") or "(empty)",
            )
        else:
            log.info("run_tools: %r OK (exit 0)", r.get("name", "?"))

    return results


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
    return result


def git_run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return _run(config.GIT_CMD, args, cwd=config.WORK_DIR, check=check)


def ensure_git_repo() -> None:
    if (config.WORK_DIR / ".git").exists():
        return
    log.info("Initializing git repo in %s", config.WORK_DIR)
    r = _run(config.GIT_CMD, ["init", "-b", "main"], cwd=config.WORK_DIR, check=False)
    if r.returncode != 0:
        _run(config.GIT_CMD, ["init"], cwd=config.WORK_DIR, check=False)
    for key, val in [
        ("user.email", "agent@overnight.local"),
        ("user.name", "Overnight Agent"),
    ]:
        existing = _run(config.GIT_CMD, ["config", key], cwd=config.WORK_DIR, check=False)
        if not existing.stdout.strip():
            _run(config.GIT_CMD, ["config", "--local", key, val], cwd=config.WORK_DIR, check=False)
    git_run(["commit", "--allow-empty", "-m", "chore: initial commit"])


def create_task_branch(branch: str, base: str) -> None:
    commit_all("chore: commit review artifacts")
    r = _run(config.GIT_CMD, ["checkout", base], cwd=config.WORK_DIR, check=False)
    if r.returncode != 0:
        log.warning(
            "git checkout %s failed: %s — cleaning working tree and retrying",
            base, (r.stderr or r.stdout).strip(),
        )
        _run(config.GIT_CMD, ["clean", "-fd"], cwd=config.WORK_DIR, check=False)
        git_run(["checkout", "-f", base])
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


def squash_branch_commits(base_branch: str, message: str) -> str | None:
    r = git_run(["rev-list", "--count", f"{base_branch}..HEAD"], check=False)
    if r.returncode != 0:
        log.warning("Could not count commits ahead of %s — skipping squash", base_branch)
        return None
    count = int(r.stdout.strip() or "0")
    if count <= 1:
        log.info("Only %d commit(s) ahead of %s — no squash needed", count, base_branch)
        return git_run(["rev-parse", "HEAD"], check=False).stdout.strip() or None
    log.info("Squashing %d commit(s) into one clean commit...", count)
    git_run(["reset", "--soft", base_branch])
    git_run(["commit", "-m", message])
    sha = git_run(["rev-parse", "HEAD"]).stdout.strip()
    log.info("Squashed → %s", sha[:12])
    return sha


def get_diff(base: str) -> str:
    result = git_run(["diff", f"{base}...HEAD"], check=False)
    return result.stdout or "(empty diff)"


def check_python_syntax(py_paths: list[str], work_dir: Path) -> list[dict]:
    failures = []
    for rel_path in py_paths:
        if not rel_path.endswith(".py"):
            continue
        p = work_dir / rel_path
        if not p.exists():
            continue
        try:
            ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=rel_path)
        except SyntaxError as exc:
            context = f"  {exc.text.rstrip()}" if exc.text else ""
            stderr = f"SyntaxError: {exc.msg}\n  --> {rel_path}:{exc.lineno}\n{context}"
            log.warning("Syntax error in %s line %s: %s", rel_path, exc.lineno, exc.msg)
            failures.append({
                "name": "syntax-check",
                "stdout": "",
                "stderr": stderr,
                "exit_code": 1,
                "status": "finding",
            })
    return failures


def normalize_repo_rel_path(p: str) -> str:
    return p.replace("\\", "/").strip().lstrip("./")


# One-line Ruff summaries from compact_linter_stdout, or ``--> path:line:col`` lines.
_PATH_FROM_LINT_LINE = re.compile(
    r"^((?:[\w.-]|/|_)+\.(?:py|pyi)):(\d+):(\d+):\s",
)


def path_from_lint_summary_line(line: str) -> str | None:
    n = line.replace("\\", "/").strip()
    m = _PATH_FROM_LINT_LINE.match(n)
    if m:
        return normalize_repo_rel_path(m.group(1))
    m2 = re.search(r"-->\s+(\S+?):(\d+):(\d+)\s*$", n)
    if m2:
        cand = m2.group(1).strip()
        if cand.endswith((".py", ".pyi")):
            return normalize_repo_rel_path(cand)
    return None


def filter_linter_output_to_touched(stdout: str, touched_py: list[str] | None) -> str:
    """Keep only diagnostics whose path is in touched_py (repo-relative)."""
    if not touched_py or not (stdout or "").strip():
        return stdout
    touched = {normalize_repo_rel_path(p) for p in touched_py}
    kept: list[str] = []
    for line in stdout.splitlines():
        ls = line.strip()
        if not ls:
            continue
        if ls.startswith("…") and "more issue" in ls:
            continue
        p = path_from_lint_summary_line(line)
        if p is None:
            continue
        if p in touched:
            kept.append(line.rstrip())
    return "\n".join(kept)


def filter_linter_failure_for_touched(failure: dict, touched_py: list[str] | None) -> dict:
    """Drop lint stdout lines outside touched_py; leave syntax/tests/other tools unchanged."""
    name = (failure.get("name") or "").lower()
    if "lint" not in name or not touched_py:
        return failure
    out = dict(failure)
    if out.get("stdout"):
        out["stdout"] = filter_linter_output_to_touched(out["stdout"], touched_py)
    return out


def filter_failures_lint_to_touched(
    failures: list[dict], touched_py: list[str] | None
) -> list[dict]:
    if not touched_py:
        return list(failures)
    return [filter_linter_failure_for_touched(f, touched_py) for f in failures]


def failures_have_actionable_output(failures: list[dict]) -> bool:
    return any((f.get("stdout") or "").strip() or (f.get("stderr") or "").strip() for f in failures)


def filter_gitignored(files: list[dict]) -> list[dict]:
    kept = []
    for f in files:
        r = _run(config.GIT_CMD, ["check-ignore", "-q", f["path"]], cwd=config.WORK_DIR, check=False)
        if r.returncode == 0:
            log.warning("Skipping git-ignored path from LLM output: %s", f["path"])
        else:
            kept.append(f)
    return kept


def write_files(files: list[dict]) -> None:
    for f in files:
        path = config.WORK_DIR / f["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        content = f["content"]
        path.write_text(content, encoding="utf-8")
        nlines = len(content.splitlines())
        log.info("  wrote %s (new file, %d lines, %d chars)", f["path"], nlines, len(content))


def log_git_diff_stat(work_dir: Path, *, max_chars: int = 4000) -> None:
    """Log `git diff --stat` for unstaged changes (compact overview of edits)."""
    try:
        res = subprocess.run(
            [config.GIT_CMD, "diff", "--stat"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if res.returncode != 0:
        return
    out = (res.stdout or "").strip()
    if not out:
        return
    if len(out) > max_chars:
        out = out[: max_chars - 24] + "\n… (diff stat truncated)"
    log.info("  git diff --stat:\n%s", out)


def merge_files(base: list[dict], updates: list[dict]) -> list[dict]:
    index = {f["path"]: f for f in base}
    for f in updates:
        index[f["path"]] = f
    return list(index.values())
