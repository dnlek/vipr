"""Browser agent repro: a vision model drives Playwright from screenshots to reproduce a UI bug."""

from __future__ import annotations

import base64
import json
import logging
import subprocess
import time

from .llm import ollama_chat
from .llm_parsing import extract_json

log = logging.getLogger(__name__)

_PROMPT = (
    "You reproduce a UI bug in a browser. Issue:\n{issue}\n\n"
    "Steps taken so far: {steps}\n{feedback}"
    "The image is the current page. Reply with ONLY one JSON action: "
    '{{"action": "click|type|goto|done", "selector": str, "text": str, "url": str, '
    '"reproduced": true|false, "evidence": str}}. '
    "click needs selector; type needs selector + text; goto needs url; "
    "done needs reproduced + evidence (what you saw)."
)


def _apply(page, act: dict) -> None:
    kind = act.get("action")
    if kind == "click":
        page.click(str(act["selector"]), timeout=5000)
    elif kind == "type":
        page.fill(str(act["selector"]), str(act.get("text", "")), timeout=5000)
    elif kind == "goto":
        page.goto(str(act["url"]), wait_until="domcontentloaded", timeout=10000)
    else:
        raise ValueError(f"unknown action {kind!r}")


def repro_ui_bug(issue_text: str, page, chat=ollama_chat, max_steps: int = 8) -> dict:
    """``reproduced`` is None when the model never says done (max_steps, two errors in a row)."""
    out: dict = {"reproduced": None, "steps": [], "evidence": "", "screenshot": ""}
    feedback = ""
    for _ in range(max_steps):
        uri = "data:image/png;base64," + base64.b64encode(page.screenshot()).decode("ascii")
        out["screenshot"] = uri
        raw = chat(
            [{
                "role": "user",
                "content": _PROMPT.format(
                    issue=issue_text, steps=json.dumps(out["steps"]), feedback=feedback
                ),
                "images": [uri],
            }],
            temperature=0.0,
            max_tokens=512,
            tag="browser-repro",
            role="vision",
        )
        act = extract_json(raw or "")
        err = ""
        if not isinstance(act, dict) or act.get("action") not in ("click", "type", "goto", "done"):
            err = f"Invalid reply (need one JSON action): {str(raw)[:200]}"
        elif act["action"] == "done":
            out["steps"].append(act)
            if isinstance(act.get("reproduced"), bool):
                out["reproduced"] = act["reproduced"]
            out["evidence"] = str(act.get("evidence") or "")
            return out
        else:
            try:
                _apply(page, act)
                out["steps"].append(act)
            except Exception as e:
                err = f"Action {json.dumps(act)} failed: {e}"
        if err:
            if feedback:
                log.warning("Browser repro stopped: %s", err)
                out["evidence"] = err
                return out
            feedback = f"Previous step error: {err}\n"
        else:
            feedback = ""
    return out


def run_browser_repro(issue_text: str, pw_config: dict) -> dict:
    """Open chromium at ``base_url`` (starting ``start_cmd`` first) and run :func:`repro_ui_bug`."""
    out: dict = {"reproduced": None, "steps": [], "evidence": "", "screenshot": ""}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("Playwright not installed. Skipping browser repro")
        return out

    proc = None
    if pw_config.get("start_cmd"):
        proc = subprocess.Popen(
            pw_config["start_cmd"], shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        time.sleep(pw_config.get("wait_ms", 3000) / 1000.0)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_context().new_page()
                page.goto(
                    pw_config.get("base_url", "http://localhost:3000"),
                    wait_until="domcontentloaded",
                    timeout=10000,
                )
                return repro_ui_bug(issue_text, page)
            finally:
                browser.close()
    finally:
        if proc:
            proc.terminate()
