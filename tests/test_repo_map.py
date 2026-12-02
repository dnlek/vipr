"""Tests for reference-sorted repo map."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator import config
from orchestrator.repo_map import (
    build_repo_map,
    compute_import_edges,
    format_repo_map,
    pagerank,
    rank_python_paths,
)


class TestRepoMap(unittest.TestCase):
    def test_empty_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            assert build_repo_map(Path(tmp)) == ""

    def test_sorts_by_inbound_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "y.py").write_text("pass\n")
            (root / "x.py").write_text("import y\n")
            (root / "z.py").write_text("import y\nimport x\n")
            m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            assert lines == ["y.py", "x.py", "z.py"], lines

    def test_relative_import_counts_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("")
            (root / "pkg" / "b.py").write_text("X = 1\n")
            (root / "pkg" / "a.py").write_text("from . import b\n")
            (root / "root_import.py").write_text("import pkg.b\n")
            m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            # pkg/b.py referenced from pkg/a.py and root_import.py
            assert lines[0] == "pkg/b.py", lines
            assert "pkg/a.py" in lines and "root_import.py" in lines

    def test_max_repo_map_files_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(6):
                (root / f"f{i}.py").write_text("pass\n")
            with patch.object(config, "MAX_REPO_MAP_FILES", 3):
                m = build_repo_map(root)
            lines = [ln for ln in m.splitlines() if ln.endswith(".py")]
            assert len(lines) == 3
            assert "MAX_REPO_MAP_FILES" in m or "lower-ranked" in m

    def test_keyword_ranks_matches_before_import_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "popular.py").write_text("v = 1\n")
            for i in range(6):
                (root / f"im{i}.py").write_text("import popular\n")
            (root / "hi.py").write_text("pass\n")
            for i in range(3):
                (root / f"h{i}.py").write_text("import hi\n")
            (root / "low_refs.py").write_text(
                "# needle needle needle\nimport hi\n"
            )  # keyword hits in content; few inbound refs
            (root / "path_needle_x.py").write_text("pass\n")  # path contains needle
            ranked = rank_python_paths(
                root,
                sorted(
                    [
                        "popular.py",
                        "hi.py",
                        "low_refs.py",
                        "path_needle_x.py",
                        *[f"im{i}.py" for i in range(6)],
                        *[f"h{i}.py" for i in range(3)],
                    ]
                ),
                {
                    "popular.py": 6,
                    "hi.py": 3,
                    "low_refs.py": 0,
                    "path_needle_x.py": 0,
                    **{f"im{i}.py": 0 for i in range(6)},
                    **{f"h{i}.py": 0 for i in range(3)},
                },
                keyword="needle",
            )
            paths = [p for p, _, _ in ranked]
            assert paths[0] == "low_refs.py", paths
            assert paths[1] == "path_needle_x.py", paths
            assert paths[2] == "popular.py", paths

    def test_pagerank_transitive_chain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("pass\n")
            (root / "b.py").write_text("import a\n")
            (root / "c.py").write_text("import b\n")
            (root / "d.py").write_text("import b\n")
            scores = pagerank(compute_import_edges(root))
            assert scores["a.py"] > scores["b.py"] > scores["c.py"]
            lines = [ln for ln in format_repo_map(root).splitlines() if ln.endswith(".py")]
            assert lines[0] == "a.py", lines

    def test_call_edge_even_if_import_filtered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("from b import helper\nhelper()\n")
            (root / "b.py").write_text("def helper():\n    pass\n")
            with patch("orchestrator.repo_map._import_targets", return_value=set()):
                edges = compute_import_edges(root)
            assert edges["a.py"] == {"b.py"}, edges

    def test_attribute_call_makes_no_call_edge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("x = object()\nx.helper()\n")
            (root / "b.py").write_text("def helper():\n    pass\n")
            with patch("orchestrator.repo_map._import_targets", return_value=set()):
                edges = compute_import_edges(root)
            assert edges["a.py"] == set(), edges

    def test_pagerank_most_imported_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hub.py").write_text("pass\n")
            (root / "other.py").write_text("pass\n")
            for n in "xyz":
                (root / f"{n}.py").write_text("import hub\n")
            (root / "w.py").write_text("import other\n")
            scores = pagerank(compute_import_edges(root))
            assert max(scores, key=scores.get) == "hub.py"
            assert abs(sum(scores.values()) - 1.0) < 1e-6

    def test_format_repo_map_keyword_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "z.py").write_text("pass\n")
            m = format_repo_map(root, keyword="z", show_scores=True)
            assert "keyword" in m.lower() or "substring" in m.lower() or "path or content" in m
            assert "refs=" in m
