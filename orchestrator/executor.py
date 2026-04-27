import logging
import config
from orchestrator.__main__ import apply_fixes

logger = logging.getLogger(__name__)


def run_fix_cycles(task, current_files, reviews, no_delta_context=False):
    prev_files = None

    for cycle in range(1, config.MAX_CYCLES + 1):
        logger.info(f"Starting fix cycle {cycle}/{config.MAX_CYCLES}")

        result = apply_fixes(
            task=task,
            current_files=current_files,
            reviews=reviews,
            prev_files=prev_files,
            no_delta_context=no_delta_context,
        )

        prev_files = current_files
        current_files = result["files"]

        if not result.get("needs_more_fixes", False):
            break

    return current_files
