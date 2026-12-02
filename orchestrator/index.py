"""Local retrieval index: chunk repo files, embed via Ollama, store in SQLite under ``.vipr/``."""

from __future__ import annotations

import array
import hashlib
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

import requests
import tiktoken

from . import config
from .chunking import assign_chunk_indices, build_chunk_specs

log = logging.getLogger(__name__)

Embedder = Callable[[list[str]], list[list[float]]]

INDEX_DB = Path(".vipr") / "retrieval.db"
CHUNK_MAX_TOKENS = 512
CHUNK_OVERLAP_TOKENS = 64
EMBED_BATCH = 32
_SUFFIXES = {".py", ".md", ".toml", ".txt", ".rst", ".js", ".ts", ".tsx", ".json", ".yaml", ".yml"}
_SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".git", ".tox", "dist", "build"}
_MAX_FILE_BYTES = 1_000_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    hash TEXT NOT NULL,
    model TEXT NOT NULL,
    chunk_type TEXT,
    text TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (path, chunk_index)
);
CREATE INDEX IF NOT EXISTS chunks_hash ON chunks(hash, model);
"""


def ollama_embed(texts: list[str]) -> list[list[float]]:
    """Embed *texts* with ``config.EMBED_MODEL`` via Ollama ``/api/embed``."""
    out: list[list[float]] = []
    url = f"{config.OLLAMA_URL.rstrip('/')}/api/embed"
    for i in range(0, len(texts), EMBED_BATCH):
        r = requests.post(
            url,
            json={"model": config.EMBED_MODEL, "input": texts[i : i + EMBED_BATCH]},
            timeout=120,
        )
        r.raise_for_status()
        embs = r.json().get("embeddings")
        if not isinstance(embs, list) or len(embs) != len(texts[i : i + EMBED_BATCH]):
            raise ValueError("ollama /api/embed returned unexpected embeddings")
        out.extend([float(x) for x in e] for e in embs)
    return out


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    a = array.array("f")
    a.frombytes(blob)
    return a.tolist()


def _iter_files(root: Path):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in _SKIP_DIRS or part == ".vipr" for part in rel.parts):
            continue
        if p.suffix.lower() in _SUFFIXES and p.is_file() and p.stat().st_size <= _MAX_FILE_BYTES:
            yield rel.as_posix(), p


def _encoding() -> tiktoken.Encoding:
    for name in ("o200k_base", "cl100k_base"):
        try:
            return tiktoken.get_encoding(name)
        except KeyError:
            continue
    raise RuntimeError("tiktoken encodings unavailable")


def build_index(repo_root: Path | str, embed: Embedder | None = None) -> dict[str, int]:
    """
    Sync the index with *repo_root*: embed only chunks whose (text hash, model) is not
    already stored, drop rows for chunks no longer present. Returns counts.
    """
    root = Path(repo_root).resolve()
    embed = embed or ollama_embed
    model = config.EMBED_MODEL
    enc = _encoding()
    db = root / INDEX_DB
    db.parent.mkdir(parents=True, exist_ok=True)

    wanted: list[tuple[str, int, str, str | None, str]] = []  # path, idx, hash, type, text
    for rel, p in _iter_files(root):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            log.warning("index: cannot read %s", rel)
            continue
        specs = build_chunk_specs(rel, enc, text, CHUNK_MAX_TOKENS, CHUNK_OVERLAP_TOKENS)
        assign_chunk_indices(specs)
        for s in specs:
            t = str(s["text"])
            h = hashlib.sha256(t.encode("utf-8")).hexdigest()
            wanted.append((rel, int(s["chunk_index"]), h, s.get("chunk_type"), t))  # type: ignore[arg-type]

    with sqlite3.connect(db) as conn:
        conn.executescript(_SCHEMA)
        known = {
            h: (dim, blob)
            for h, dim, blob in conn.execute(
                "SELECT hash, dim, vector FROM chunks WHERE model = ?", (model,)
            )
        }
        todo: dict[str, str] = {}
        for _, _, h, _, t in wanted:
            if h not in known and h not in todo:
                todo[h] = t
        if todo:
            hashes = list(todo)
            vecs = embed([todo[h] for h in hashes])
            if len(vecs) != len(hashes):
                raise ValueError("embedder returned wrong number of vectors")
            for h, v in zip(hashes, vecs, strict=True):
                known[h] = (len(v), _pack(v))
        before = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        conn.execute("DELETE FROM chunks")
        conn.executemany(
            "INSERT INTO chunks (path, chunk_index, hash, model, chunk_type, text, dim, vector) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(rel, i, h, model, ct, t, *known[h]) for rel, i, h, ct, t in wanted],
        )
    return {"chunks": len(wanted), "embedded": len(todo), "previous": before}


def load_vectors(repo_root: Path | str) -> list[dict]:
    """Load indexed chunks as dicts: path, chunk_index, chunk_type, text, vector."""
    db = Path(repo_root).resolve() / INDEX_DB
    if not db.exists():
        return []
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT path, chunk_index, chunk_type, text, vector "
            "FROM chunks ORDER BY path, chunk_index"
        ).fetchall()
    return [
        {"path": p, "chunk_index": i, "chunk_type": ct, "text": t, "vector": _unpack(v)}
        for p, i, ct, t, v in rows
    ]
