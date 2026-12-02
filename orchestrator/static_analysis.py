"""[review] static = ["ruff"]: run linters on changed files, inject output into review prompt."""

import logging
import re
import shlex
import shutil

from . import config
from .executor import run_tools

log = logging.getLogger("orchestrator")

# shortcut: ruff only (approved 2026-12-01), add tools here / via config when needed
TOOLS = {"ruff": ("ruff", "ruff check --output-format=concise {files}")}


def changed_files(diff: str) -> list[str]:
    return re.findall(r"^\+\+\+ b/(\S+)", diff, re.M)


def static_block(cfg: dict, diff: str) -> str:
    names = ((cfg or {}).get("review") or {}).get("static") or []
    files = changed_files(diff) if names else []
    if not files:
        return ""
    specs = []
    for n in names:
        binary, tmpl = TOOLS.get(n, (n, ""))
        if not tmpl or not shutil.which(binary):
            log.warning("[static] %s unavailable, skipped", n)
            continue
        specs.append({"name": n, "command": tmpl.format(files=" ".join(map(shlex.quote, files)))})
    if not specs:
        return ""
    out = ""
    for r in run_tools(specs, config.WORK_DIR, "", ""):
        text = (r.get("stdout") or "").strip()
        if text:
            out += f"\n### {r['name']}\n```\n{text}\n```\n"
    if not out:
        return ""
    return (
        "\n\nStatic analysis already ran; focus on what it cannot detect:" + out
    )
