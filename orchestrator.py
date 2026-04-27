import os
import signal
import shlex
import shutil
import subprocess
import sys
import json
import re
import logging
from pathlib import Path
from datetime import datetime, UTC
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

# ... [rest of imports and constants remain unchanged] ...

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

# ... [rest of the file remains unchanged] ...
