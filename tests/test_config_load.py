"""Tests for layered ``.vipr`` TOML loading (user + repo)."""

import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.config import _deep_merge_dict, load_config_file


class TestDeepMerge(unittest.TestCase):
    def test_nested_merge(self):
        base = {"a": 1, "m": {"x": 1, "y": 2}}
        over = {"m": {"y": 9, "z": 3}, "b": 2}
        out = _deep_merge_dict(base, over)
        self.assertEqual(out["a"], 1)
        self.assertEqual(out["b"], 2)
        self.assertEqual(out["m"], {"x": 1, "y": 9, "z": 3})

    def test_list_replaced(self):
        out = _deep_merge_dict(
            {"cycle": {"tools": [{"name": "a"}]}},
            {"cycle": {"tools": [{"name": "b"}]}},
        )
        self.assertEqual(out["cycle"]["tools"], [{"name": "b"}])


class TestLoadConfigFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_user_then_repo_merge(self):
        home = self.home
        (self.home / ".config" / "vipr").mkdir(parents=True)
        (self.home / ".config" / "vipr" / "config.toml").write_text(
            textwrap.dedent(
                """
                [models]
                plan = "user-plan"
                embed = "user-embed"
                """
            ),
            encoding="utf-8",
        )
        repo = self.root / "repo"
        repo.mkdir()
        (repo / ".vipr.toml").write_text(
            textwrap.dedent(
                """
                [models]
                embed = "repo-embed"
                """
            ),
            encoding="utf-8",
        )
        with mock.patch("orchestrator.config.Path.home", return_value=home):
            cfg = load_config_file([repo])
        self.assertEqual(cfg["models"]["plan"], "user-plan")
        self.assertEqual(cfg["models"]["embed"], "repo-embed")

    def test_second_repo_dir_overrides_first(self):
        home = self.home
        d1 = self.root / "d1"
        d2 = self.root / "d2"
        d1.mkdir()
        d2.mkdir()
        (d1 / ".vipr.toml").write_text('[models]\nembed = "one"\n', encoding="utf-8")
        (d2 / ".vipr.toml").write_text('[models]\nembed = "two"\n', encoding="utf-8")
        with mock.patch("orchestrator.config.Path.home", return_value=home):
            cfg = load_config_file([d1, d2])
        self.assertEqual(cfg["models"]["embed"], "two")

    def test_user_only_no_repo(self):
        home = self.home
        (self.home / ".config" / "vipr").mkdir(parents=True)
        (self.home / ".config" / "vipr" / "config.toml").write_text(
            "[models]\nplan = \"solo\"\n",
            encoding="utf-8",
        )
        repo = self.root / "empty-repo"
        repo.mkdir()
        with mock.patch("orchestrator.config.Path.home", return_value=home):
            cfg = load_config_file([repo])
        self.assertEqual(cfg["models"]["plan"], "solo")

    def test_neither_file(self):
        home = self.home
        repo = self.root / "no-config"
        repo.mkdir()
        with mock.patch("orchestrator.config.Path.home", return_value=home):
            cfg = load_config_file([repo])
        self.assertEqual(cfg, {})
