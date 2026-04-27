import concurrent.futures
import logging
import os
import shlex
import shutil
import signal
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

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
