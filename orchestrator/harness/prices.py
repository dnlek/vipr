"""OpenRouter model prices (cached in the store, 24 h) and job cost estimates."""

from __future__ import annotations

import logging
import statistics
import time
from typing import Any

import requests

from orchestrator.harness import store

log = logging.getLogger(__name__)

MODELS_URL = "https://openrouter.ai/api/v1/models"
MAX_AGE_S = 24 * 3600
# shortcut: flat image tokens, use the provider's image pricing when vision volume grows
IMAGE_TOKENS = 1000
HISTORY = 200
_SESSION = requests.Session()


def _bare(model: str) -> str:
    return model.split(":", 1)[1] if model.startswith("openrouter:") else model


def refresh(db: str | None = None) -> None:
    """Re-fetch prices when the table is empty or older than 24 h. Failure keeps old rows."""
    try:
        conn = store._connect(store.resolve_path(db))
        last = conn.execute("SELECT MAX(fetched_at) FROM prices").fetchone()[0]
        if last is not None and time.time() - last < MAX_AGE_S:
            return
        resp = _SESSION.get(MODELS_URL, timeout=15)
        resp.raise_for_status()
        now = time.time()
        rows = []
        for m in resp.json()["data"]:
            pr = m.get("pricing") or {}
            try:
                rows.append((m["id"], float(pr["prompt"]), float(pr["completion"]), now))
            except (KeyError, TypeError, ValueError):
                continue
        if rows:
            store._write(
                db, "INSERT OR REPLACE INTO prices(model, prompt, completion, fetched_at)"
                " VALUES(?,?,?,?)", rows,
            )  # fmt: skip
    except Exception as e:  # never fail a job over prices
        log.warning("price refresh failed: %s", e)


def _price(db: str | None, model: str) -> tuple[float, float] | None:
    row = (
        store._connect(store.resolve_path(db))
        .execute("SELECT prompt, completion FROM prices WHERE model=?", (_bare(model),))
        .fetchone()
    )
    return (row[0], row[1]) if row else None


def _completion_tokens(db: str | None, kind: str, model: str, max_tokens: int) -> float:
    rows = (
        store._connect(store.resolve_path(db))
        .execute(
            "SELECT tokens_out FROM calls WHERE kind=? AND model=? AND outcome='ok'"
            " AND tokens_out IS NOT NULL ORDER BY id DESC LIMIT ?",
            (kind, _bare(model), HISTORY),
        )
        .fetchall()
    )
    return statistics.median(r[0] for r in rows) if rows else max_tokens / 2


def estimate(job: Any, model: str, db: str | None = None, knowledge: str = "") -> float | None:
    """USD estimate for one call of `job` on `model`; None when the price or DB is unavailable."""
    try:
        from orchestrator.index import _encoding

        refresh(db)
        price = _price(db, model)
        if price is None:
            return None
        enc = _encoding()
        text = "\n".join(p for p in (job.system, knowledge, job.prompt) if p)
        pt = len(enc.encode(text, disallowed_special=())) + (IMAGE_TOKENS if job.image else 0)
        ct = _completion_tokens(db, job.kind, model, job.max_tokens)
        return pt * price[0] + ct * price[1]
    except Exception as e:
        log.warning("estimate failed: %s", e)
        return None
