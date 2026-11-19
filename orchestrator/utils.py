"""Utility functions for the orchestrator."""

import hashlib
from pathlib import Path

CHUNK_SIZE = 8192


def calculate_file_hash(filepath: Path) -> str:
    """Return the SHA-256 hex digest of a file, reading in chunks."""
    h = hashlib.sha256()
    with Path(filepath).open("rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()
