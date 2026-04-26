"""Tests for orchestrator.py — review fetching, formatting, and fix application."""

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import orchestrator as orc


# ── Helpers ───────────────────────────────────────────────────────────────────

def _completed(stdout: str | list | dict, returncode: int = 0) -> subprocess.CompletedProcess:
    body = json.dumps(stdout) if not isinstance(stdout, str) else stdout
    return subprocess.CompletedProcess([], returncode, body, "")


def _failed() -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], 1, "", "error")


# ── gh_fetch_pr_comments ──────────────────────────────────────────────────────

class TestGhFetchPrComments:
    def setup_method(self):
        orc.GITHUB_OWNER = "testorg"
        orc.GITHUB_REPO = "testrepo"

    def _patch(self, pr_view_result, api_result):
        return patch.object(orc, "gh_run", side_effect=[pr_view_result, api_result])

    def test_empty_pr_returns_empty_string(self):
        with self._patch(
            _completed({"comments": [], "reviews": []}),
            _completed([]),
        ):
            assert orc.gh_fetch_pr_comments(1) == ""

    def test_timeline_comment_included(self):
        with self._patch(
            _completed({"comments": [{"author": {"login": "alice"}, "body": "looks good"}], "reviews": []}),
            _completed([]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "[alice — comment]" in result
        assert "looks good" in result

    def test_review_body_included(self):
        with self._patch(
            _completed({"comments": [], "reviews": [{"author": {"login": "bob"}, "body": "needs work", "state": "CHANGES_REQUESTED"}]}),
            _completed([]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "[bob — review (CHANGES_REQUESTED)]" in result
        assert "needs work" in result

    def test_inline_comment_included(self):
        with self._patch(
            _completed({"comments": [], "reviews": []}),
            _completed([{"user": {"login": "carol"}, "path": "src/auth.py", "line": 42, "body": "use bcrypt"}]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "[carol — inline src/auth.py:42]" in result
        assert "use bcrypt" in result

    def test_inline_falls_back_to_original_line(self):
        with self._patch(
            _completed({"comments": [], "reviews": []}),
            _completed([{"user": {"login": "dave"}, "path": "main.py", "line": None, "original_line": 7, "body": "note"}]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "main.py:7" in result

    def test_all_three_sources_combined(self):
        with self._patch(
            _completed({
                "comments": [{"author": {"login": "a"}, "body": "comment text"}],
                "reviews": [{"author": {"login": "b"}, "body": "review text", "state": "APPROVED"}],
            }),
            _completed([{"user": {"login": "c"}, "path": "f.py", "line": 1, "body": "inline text"}]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "comment text" in result
        assert "review text" in result
        assert "inline text" in result
        assert result.count("---") == 2  # three parts separated by two dividers

    def test_pr_view_failure_still_fetches_inline(self):
        with self._patch(
            _failed(),
            _completed([{"user": {"login": "x"}, "path": "y.py", "line": 5, "body": "inline only"}]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "inline only" in result

    def test_empty_review_body_skipped(self):
        with self._patch(
            _completed({"comments": [], "reviews": [{"author": {"login": "z"}, "body": "", "state": "APPROVED"}]}),
            _completed([]),
        ):
            assert orc.gh_fetch_pr_comments(1) == ""

    def test_multiple_parts_joined_by_separator(self):
        with self._patch(
            _completed({"comments": [{"author": {"login": "a"}, "body": "one"}, {"author": {"login": "b"}, "body": "two"}], "reviews": []}),
            _completed([]),
        ):
            result = orc.gh_fetch_pr_comments(1)
        assert "---" in result
        assert "one" in result
        assert "two" in result


# ── format_review_comment ─────────────────────────────────────────────────────

class TestFormatReviewComment:
    def _review(self, **kwargs):
        base = {
            "perspective": "security",
            "role": "Security Engineer",
            "score": 4,
            "verdict": "request_changes",
            "summary": "Found one issue",
        }
        return {**base, **kwargs}

    def test_action_items_rendered_with_location(self):
        review = self._review(action_items=[
            {"file": "auth.py", "line": 10, "problem": "md5 used for hashing", "fix": "replace with bcrypt"},
        ])
        text = orc.format_review_comment(review, cycle=1)
        assert "`auth.py:10`" in text
        assert "md5 used for hashing" in text
        assert "**Fix:** replace with bcrypt" in text

    def test_action_item_without_line(self):
        review = self._review(action_items=[
            {"file": "config.py", "line": None, "problem": "hardcoded secret", "fix": "use env var"},
        ])
        text = orc.format_review_comment(review, cycle=1)
        assert "`config.py`" in text
        assert ":None" not in text

    def test_approve_shows_checkmark(self):
        review = self._review(verdict="approve", score=0, action_items=[])
        text = orc.format_review_comment(review, cycle=1)
        assert "✅" in text
        assert "approve" in text

    def test_request_changes_shows_cycle_icon(self):
        review = self._review(verdict="request_changes", action_items=[])
        text = orc.format_review_comment(review, cycle=2)
        assert "🔄" in text
        assert "Cycle 2" in text

    def test_backwards_compat_issues_suggestions(self):
        review = self._review(issues=["old issue"], suggestions=["old suggestion"])
        text = orc.format_review_comment(review, cycle=1)
        assert "old issue" in text
        assert "old suggestion" in text

    def test_action_items_takes_priority_over_legacy(self):
        review = self._review(
            action_items=[{"file": "a.py", "line": 1, "problem": "p", "fix": "f"}],
            issues=["legacy issue"],
        )
        text = orc.format_review_comment(review, cycle=1)
        assert "Action items" in text
        assert "legacy issue" not in text

    def test_string_action_item_rendered_as_bullet(self):
        review = self._review(action_items=["plain string item"])
        text = orc.format_review_comment(review, cycle=1)
        assert "- plain string item" in text


# ── apply_fixes review_text construction ─────────────────────────────────────

class TestApplyFixesReviewText:
    """Test the review_text construction inside apply_fixes by inspecting what
    gets passed to ollama_chat_json."""

    def _call(self, reviews, pr_context=None):
        captured = {}

        def fake_ollama(messages, **_kwargs):
            captured["msg"] = messages[-1]["content"]
            return {"files": [], "summary": "ok"}

        with patch.object(orc, "ollama_chat_json", side_effect=fake_ollama):
            orc.apply_fixes(
                task={"title": "T", "description": ""},
                current_files=[],
                reviews=reviews,
                pr_context=pr_context,
            )
        return captured.get("msg", "")

    def test_action_items_appear_with_location(self):
        reviews = [{
            "verdict": "request_changes",
            "role": "Security Engineer",
            "perspective": "security",
            "score": 5,
            "action_items": [{"file": "app.py", "line": 20, "problem": "SQL injection", "fix": "use parameterized queries"}],
        }]
        msg = self._call(reviews)
        assert "[app.py:20] Problem: SQL injection" in msg
        assert "[app.py:20] Fix: use parameterized queries" in msg

    def test_approved_reviews_skipped(self):
        reviews = [
            {"verdict": "approve", "role": "QA", "perspective": "qa", "score": 0, "action_items": [{"file": "x.py", "line": 1, "problem": "p", "fix": "f"}]},
        ]
        msg = self._call(reviews)
        assert "all reviewers approved" in msg

    def test_pr_context_appended_not_replacing(self):
        reviews = [{
            "verdict": "request_changes",
            "role": "Security Engineer",
            "perspective": "security",
            "score": 5,
            "action_items": [{"file": "a.py", "line": 1, "problem": "issue", "fix": "fix it"}],
        }]
        msg = self._call(reviews, pr_context="human reviewer said: fix the typo")
        assert "[a.py:1] Problem: issue" in msg
        assert "human reviewer said: fix the typo" in msg

    def test_legacy_issues_still_rendered(self):
        reviews = [{
            "verdict": "request_changes",
            "role": "QA",
            "perspective": "qa",
            "score": 3,
            "issues": ["missing test for edge case"],
            "suggestions": ["add null input test"],
        }]
        msg = self._call(reviews)
        assert "missing test for edge case" in msg
        assert "add null input test" in msg


# ── classify_diff ─────────────────────────────────────────────────────────────

class TestClassifyDiff:
    def _diff(self, *paths):
        return "\n".join(f"+++ b/{p}" for p in paths)

    def test_empty_diff_returns_generic_only(self):
        result = orc.classify_diff("")
        assert len(result) == 1
        assert result[0]["name"] == "generic"

    def test_code_files_return_all_code_reviewers(self):
        result = orc.classify_diff(self._diff("src/main.py", "src/utils.py"))
        names = {r["name"] for r in result}
        assert names == {"security", "architecture", "code_quality", "qa", "design"}

    def test_config_only_returns_security_and_generic(self):
        result = orc.classify_diff(self._diff("config/settings.yaml"))
        names = {r["name"] for r in result}
        assert names == {"security", "generic"}

    def test_docs_only_returns_generic(self):
        result = orc.classify_diff(self._diff("README.md", "docs/guide.rst"))
        names = {r["name"] for r in result}
        assert names == {"generic"}

    def test_mixed_code_and_config_returns_all_code_reviewers(self):
        result = orc.classify_diff(self._diff("app.py", "config.yaml"))
        names = {r["name"] for r in result}
        assert "security" in names
        assert "architecture" in names

    def test_typescript_files_detected_as_code(self):
        result = orc.classify_diff(self._diff("src/index.tsx", "src/api.ts"))
        names = {r["name"] for r in result}
        assert "code_quality" in names
