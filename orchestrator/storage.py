import json
import logging
from datetime import UTC, datetime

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

    (out / "implementation.json").write_text(
        json.dumps(
            {
                "summary": impl.get("summary"),
                "notes": impl.get("notes"),
                "files_written": (
                    [f["path"] for f in impl.get("new_files", [])] +
                    [e["path"] for e in impl.get("edits", [])]
                ),
            },
            indent=2,
        )
    )

    if save_review_files:
        for r in reviews:
            fname = out / f"review_{r.get('perspective', 'unknown')}.json"
            with fname.open("w") as f:
                json.dump(r, f, indent=2)

    total = sum(r.get("score", 0) for r in reviews)
    avg = total / len(reviews) if reviews else 0.0
    approvals = sum(1 for r in reviews if r.get("verdict") == "approve")

    (out / "summary.json").write_text(
        json.dumps(
            {
                "cycle": cycle,
                "timestamp": datetime.now(UTC).isoformat(),
                "total_score": total,
                "avg_score": round(avg, 2),
                "max_possible": len(reviews) * 10,
                "reviewer_count": len(reviews),
                "approvals": f"{approvals}/{len(reviews)}",
                "scores": {r.get("perspective"): r.get("score") for r in reviews},
                "verdicts": {r.get("perspective"): r.get("verdict") for r in reviews},
            },
            indent=2,
        )
    )
    log.info(
        "  Cycle %d → avg %.1f/10 (total %d/%d) | %d/%d approvals",
        cycle, avg, total, len(reviews) * 10, approvals, len(reviews),
    )
    return total
