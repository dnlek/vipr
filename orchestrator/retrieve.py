"""Hybrid retrieval over the local index: BM25 + cosine, fused with reciprocal rank fusion."""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from pathlib import Path

from . import index

log = logging.getLogger(__name__)

_TOKEN = re.compile(r"[A-Za-z0-9_]+")


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


def bm25_rank(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[int]:
    """Doc indices by BM25 score, best first; docs matching no query term are omitted."""
    toks = [_tokens(d) for d in docs]
    n = len(docs)
    if not n:
        return []
    avg = (sum(len(t) for t in toks) / n) or 1.0
    df = Counter(w for t in toks for w in set(t))
    q = set(_tokens(query))
    scores: list[tuple[float, int]] = []
    for i, t in enumerate(toks):
        tf = Counter(t)
        s = 0.0
        for w in q:
            if w not in tf:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        if s > 0:
            scores.append((s, i))
    return [i for _, i in sorted(scores, key=lambda x: (-x[0], x[1]))]


def cosine_rank(qvec: list[float], vectors: list[list[float]]) -> list[int]:
    """Vector indices by cosine similarity to *qvec*, best first."""
    qn = math.sqrt(sum(x * x for x in qvec)) or 1.0
    scored = []
    for i, v in enumerate(vectors):
        vn = math.sqrt(sum(x * x for x in v)) or 1.0
        scored.append((sum(a * c for a, c in zip(qvec, v, strict=False)) / (qn * vn), i))
    return [i for _, i in sorted(scored, key=lambda x: (-x[0], x[1]))]


def rrf_fuse(rankings: list[list], k: int = 60) -> list:
    """Reciprocal rank fusion: score(item) = sum 1/(k + rank), best first."""
    score: dict = {}
    for r in rankings:
        for pos, item in enumerate(r):
            score[item] = score.get(item, 0.0) + 1.0 / (k + pos + 1)
    order = {item: n for n, item in enumerate(dict.fromkeys(i for r in rankings for i in r))}
    return sorted(score, key=lambda x: (-score[x], order[x]))


def _start_line(root: Path, path: str, text: str) -> int | None:
    try:
        body = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    pos = body.find(text)
    return None if pos < 0 else body.count("\n", 0, pos) + 1


def hybrid_search(
    repo_root: Path | str, query: str, top_k: int = 5, embed: index.Embedder | None = None
) -> str:
    """Top-k chunks as ``path:line`` headed blocks; "" when there is no index or no hit."""
    root = Path(repo_root).resolve()
    rows = index.load_vectors(root)
    if not rows:
        return ""
    rankings = [bm25_rank(query, [r["text"] for r in rows])]
    try:
        qvec = (embed or index.default_embedder())([query])[0]
        rankings.append(cosine_rank(qvec, [r["vector"] for r in rows]))
    except Exception as e:
        log.warning("retrieve: query embedding failed (%s); BM25 only", e)
    parts = []
    for i in rrf_fuse([r for r in rankings if r])[:top_k]:
        r = rows[i]
        line = _start_line(root, r["path"], r["text"])
        head = f"{r['path']}:{line}" if line else f"{r['path']}#{r['chunk_index']}"
        parts.append(f"{head}\n{r['text']}")
    return "\n\n".join(parts)
