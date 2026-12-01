import base64
import logging
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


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
    temp_dir = tempfile.mkdtemp(prefix="vipr-screenshots-")

    proc = None
    if start_cmd:
        try:
            log.info("  [%s] Starting app: %s", perspective["name"], start_cmd)
            proc = subprocess.Popen(
                start_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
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
                    filepath = Path(temp_dir) / filename
                    page.screenshot(path=filepath)

                    with filepath.open("rb") as f:
                        img_data = base64.b64encode(f.read()).decode("utf-8")
                    data_uri = f"data:image/png;base64,{img_data}"

                    screenshots.append({
                        "filename": filename,
                        "url": data_uri,
                        "alt_text": f"Screenshot of {perspective['name']} review for {route}",
                        "path": filepath,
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
