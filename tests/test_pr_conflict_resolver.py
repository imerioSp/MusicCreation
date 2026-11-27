import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ["TESTING"] = "1"
os.environ["OPENCODE_LLM_ROUTER"] = "0"
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")
os.environ.setdefault("GITHUB_TOKEN", "ghp_test")
os.environ.setdefault("ALLOWED_USER_ID", "42")

import pr_conflict_resolver as pcr
from api import webhook as wh


class TestPrConflictResolver(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    @patch("pr_conflict_resolver.ocr._run_cmd")
    def test_list_conflicting_prs_detects_dirty_and_resolves_unknown(self, mock_cmd):
        mock_cmd.side_effect = [
            MagicMock(
                returncode=0,
                stdout=json.dumps([
                    {"number": 10, "title": "PR dirty", "headRefName": "feat/a", "baseRefName": "main", "mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY", "isDraft": False, "isCrossRepository": False},
                    {"number": 11, "title": "PR clean", "headRefName": "feat/b", "baseRefName": "main", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "isDraft": False, "isCrossRepository": False},
                    {"number": 12, "title": "PR unknown", "headRefName": "feat/c", "baseRefName": "main", "mergeable": "UNKNOWN", "mergeStateStatus": "UNKNOWN", "isDraft": False, "isCrossRepository": False},
                    {"number": 13, "title": "Draft", "headRefName": "feat/d", "baseRefName": "main", "mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY", "isDraft": True, "isCrossRepository": False},
                ]),
                stderr="",
            ),
            MagicMock(returncode=0, stdout=json.dumps({"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}), stderr=""),
        ]
        prs = pcr.list_conflicting_prs()
        self.assertEqual([p["number"] for p in prs], [10, 12])

    def test_select_conflict_models_runtime_prioritizes_top_free_coder_models(self):
        avail = [
            "opencode/beam-free",
            "opencode/deepseek-v4.1-flash-free",
            "openrouter/qwen/qwen3-coder:free",
            "openai/gpt-5",
        ]
        with patch.dict(os.environ, {"OPENCODE_MODEL": "", "OPENROUTER_API_KEY": "or-test", "TESTING": "1"}):
            models, reason = pcr.select_conflict_models_runtime(
                avail, pr_number="15", conflicted_files=["main.py"], state={}, openrouter_meta={}, use_llm_router=False
            )
        self.assertIn(models[0], ("opencode/deepseek-v4.1-flash-free", "openrouter/qwen/qwen3-coder:free"))
        self.assertNotIn("openai/gpt-5", models)
        self.assertTrue(bool(reason))

    def test_find_remaining_conflict_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.py"
            bad.write_text("x = 1\n<<<<<<< HEAD\ny = 2\n=======\ny = 3\n>>>>>>> origin/main\n", encoding="utf-8")
            good = Path(tmp) / "good.py"
            good.write_text("# ==========\nx = 1\ny = 3\n", encoding="utf-8")
            res = pcr.find_remaining_conflict_markers([str(bad), str(good)])
            self.assertEqual(res, [str(bad)])

    @patch("pr_conflict_resolver.ocr.post_pr_comment")
    @patch("pr_conflict_resolver.ocr.run_unit_tests_gate", return_value=(True, "Ran 220 tests OK"))
    @patch("pr_conflict_resolver.verify_python_syntax", return_value=(True, "ok"))
    @patch("pr_conflict_resolver.find_remaining_conflict_markers", return_value=[])
    @patch("pr_conflict_resolver.ocr.parse_review_report", return_value={"summary_it": "Conflitto risolto in main.py", "applied_fixes": ["main.py: unite entrambe le modifiche"], "tests_reviewed": "OK", "decision_proposals": []})
    @patch("pr_conflict_resolver.ocr.run_opencode_with_fallback", return_value=(True, "opencode/deepseek-v4.1-flash-free", "ok", 18.0))
    @patch("pr_conflict_resolver.ocr._git_output", return_value="main.py\ntests/test_main.py")
    @patch("pr_conflict_resolver.ocr._run_cmd")
    def test_resolve_single_pr_conflict_happy_path_commits_pushes_and_comments(
        self, mock_cmd, _git_out, _oc, _parse, _markers, _syn, _tests, mock_comment
    ):
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="", stderr=""),  # git fetch
            MagicMock(returncode=0, stdout="", stderr=""),  # git checkout -B
            MagicMock(returncode=1, stdout="CONFLICT", stderr=""),  # git merge
            MagicMock(returncode=0, stdout="", stderr=""),  # git add -A
            MagicMock(returncode=0, stdout="", stderr=""),  # git commit
            MagicMock(returncode=0, stdout="", stderr=""),  # git push
        ]
        pr = {"number": 21, "title": "Fix sync", "headRefName": "feat/sync", "baseRefName": "main", "url": "https://github.com/x/y/pull/21"}
        state = {}
        with patch.object(pcr.ocr, "_ensure_git_identity"):
            res = pcr.resolve_single_pr_conflict(pr, state, "opencode", ["opencode/deepseek-v4.1-flash-free"])
        self.assertTrue(res["resolved"])
        self.assertEqual(res["used_model"], "opencode/deepseek-v4.1-flash-free")
        self.assertEqual(res["conflicted_files"], ["main.py", "tests/test_main.py"])
        mock_comment.assert_called_once()
        self.assertEqual(state["model_stats"]["opencode/deepseek-v4.1-flash-free"]["tests_passed"], 1)

    @patch("pr_conflict_resolver._abort_merge_safely")
    @patch("pr_conflict_resolver.find_remaining_conflict_markers", return_value=["main.py"])
    @patch("pr_conflict_resolver.ocr.parse_review_report", return_value={"summary_it": "Parziale", "applied_fixes": [], "tests_reviewed": "", "decision_proposals": []})
    @patch("pr_conflict_resolver.ocr.run_opencode_with_fallback", return_value=(True, "opencode/glm-5.3-flash-free", "ok", 10.0))
    @patch("pr_conflict_resolver.ocr._git_output", return_value="main.py")
    @patch("pr_conflict_resolver.ocr._run_cmd")
    def test_resolve_single_pr_conflict_aborts_if_markers_remain(
        self, mock_cmd, _git_out, _oc, _parse, _markers, mock_abort
    ):
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=1, stdout="CONFLICT", stderr=""),
        ]
        pr = {"number": 22, "title": "Broken", "headRefName": "feat/broken", "baseRefName": "main", "url": ""}
        state = {}
        with patch.object(pcr.ocr, "_ensure_git_identity"):
            res = pcr.resolve_single_pr_conflict(pr, state, "opencode", ["opencode/glm-5.3-flash-free"])
        self.assertFalse(res["resolved"])
        self.assertIn("Marker", res["error"])
        mock_abort.assert_called_once()

    @patch("api.webhook.tg_post")
    @patch("api.opencode_commands.requests.post")
    def test_telegram_review_conflicts_command_dispatches_workflow(self, mock_post, _tg):
        mock_post.return_value = MagicMock(status_code=204)
        r = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/review conflicts 19"}})
        self.assertEqual(r.status_code, 200)
        self.assertIn("pr_conflict_resolver.yml/dispatches", mock_post.call_args.args[0])
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"]["pr_number"], "19")


if __name__ == "__main__":
    unittest.main()
