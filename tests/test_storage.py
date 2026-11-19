"""Tests for review cycle persistence."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.storage import safe_review_stem, save_cycle


class TestSafeReviewStem(unittest.TestCase):
    def test_slashes_become_underscores(self):
        assert safe_review_stem("API/UX Designer") == "API_UX_Designer"

    def test_empty(self):
        assert safe_review_stem("") == "unknown"
        assert safe_review_stem("   ") == "unknown"


class TestSaveCycle(unittest.TestCase):
    def test_writes_review_with_sanitized_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(config, "REVIEWS_DIR", root):
                reviews = [
                    {
                        "perspective": "API/UX Designer",
                        "score": 1,
                        "verdict": "request_changes",
                        "summary": "x",
                    }
                ]
                impl = {"summary": "s", "notes": "", "new_files": [], "edits": []}
                save_cycle("t1", 1, impl, reviews, save_review_files=True)
                out = root / "t1" / "cycle-1"
                assert (out / "review_API_UX_Designer.json").exists()
                data = json.loads((out / "review_API_UX_Designer.json").read_text())
                assert data["perspective"] == "API/UX Designer"
