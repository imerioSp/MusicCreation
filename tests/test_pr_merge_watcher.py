import json
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"
os.environ["OPENCODE_LLM_ROUTER"] = "0"

import pr_merge_watcher as pmw


class TestPrMergeWatcher(unittest.TestCase):
    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "PR mergiata su main"))
    def test_process_single_pr_merges_ready_pr(self, mock_merge):
        pr = {
            "number": 31,
            "title": "Ready PR",
            "headRefName": "feat/ready",
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"}],
            "url": "https://github.com/x/y/pull/31",
        }
        res = pmw.process_single_pr(pr, {}, "opencode", [])
        self.assertTrue(res["merged"])
        self.assertEqual(res["action"], "merged")
        mock_merge.assert_called_once_with("31")

    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "PR mergiata su main"))
    @patch("pr_merge_watcher.pcr.resolve_single_pr_conflict")
    def test_process_single_pr_invokes_conflict_resolver_when_conflicting(self, mock_resolve, mock_merge):
        mock_resolve.return_value = {
            "pr_number": "32",
            "resolved": True,
            "used_model": "opencode/deepseek-v4.1-flash-free",
            "summary": "Conflitti risolti",
        }
        pr = {
            "number": 32,
            "title": "Conflicting PR",
            "headRefName": "feat/conflict",
            "baseRefName": "main",
            "mergeable": "CONFLICTING",
            "mergeStateStatus": "DIRTY",
            "url": "https://github.com/x/y/pull/32",
        }
        res = pmw.process_single_pr(pr, {}, "opencode", ["opencode/deepseek-v4.1-flash-free"])
        mock_resolve.assert_called_once()
        self.assertTrue(res["merged"])
        self.assertEqual(res["action"], "conflict_resolved_and_merged")

    @patch("pr_merge_watcher.attempt_opencode_problem_fix")
    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(False, "check CI falliti: Run Unit Tests"))
    def test_process_single_pr_tries_opencode_fix_and_returns_manual_steps_on_failure(self, _m, mock_fix):
        mock_fix.return_value = {
            "fixed": False,
            "merged": False,
            "explanation": "Test falliti in test_sample.py",
            "manual_steps": ["Apri la PR #33", "Correggi test_sample.py", "Pusha il branch"],
            "used_model": "opencode/glm-5.3-flash-free",
        }
        pr = {
            "number": 33,
            "title": "Failing PR",
            "headRefName": "feat/fail",
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "BLOCKED",
            "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "FAILURE"}],
            "url": "https://github.com/x/y/pull/33",
        }
        res = pmw.process_single_pr(pr, {}, "opencode", ["opencode/glm-5.3-flash-free"])
        mock_fix.assert_called_once()
        self.assertFalse(res["merged"])
        self.assertEqual(res["action"], "needs_manual_action")
        self.assertEqual(len(res["manual_steps"]), 3)

        tg_msg = pmw.format_telegram_report([res])
        self.assertIn("PR #33", tg_msg)
        self.assertIn("Cosa fare in dettaglio:", tg_msg)
        self.assertIn("1. Apri la PR #33", tg_msg)


if __name__ == "__main__":
    unittest.main()
