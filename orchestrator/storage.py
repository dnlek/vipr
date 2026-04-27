import json
import logging

from . import config

log = logging.getLogger(__name__)


def save_cycle(
    task_id: str,
    cycle: int,
    impl: dict,
    reviews: list[dict],
    save_review_files: bool = True,
) -> int:
    out = config.REVIEWS_DIR / task_id / f"cycle-{cycle}"
    out.mkdir(parents=True, exist_ok=True)

    if save_review_files:
        for r in reviews:
            fname = out / f"{r['perspective']}.json"
            with fname.open("w") as f:
                json.dump(r, f, indent=2)

    return len(reviews)
