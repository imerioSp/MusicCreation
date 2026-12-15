import json
import os
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import opencode_reviewer as ocr
import pr_conflict_resolver as pcr
import pr_merge_watcher as pmw


class TestOpenCodeAgentsMetaMuse(unittest.TestCase):
    def test_reviewer_select_best_models_prepends_meta_muse_only_when_enabled(self):
        avail = ["opencode/deepseek-v4.1-flash-free", "openrouter/qwen/qwen3-coder:free"]

        with patch.dict(os.environ, {"META_MUSE_ENABLED": "0", "META_MUSE_API_KEY": "meta-k", "OPENCODE_MODEL": ""}, clear=False):
            models_off, _ = ocr.select_best_models_runtime(avail, effective_mode="pr", openrouter_meta={}, use_llm_router=False)
        self.assertEqual(models_off[0], "opencode/deepseek-v4.1-flash-free")
        self.assertNotIn("meta/muse-ember-1.1", models_off)

        with patch.dict(os.environ, {"META_MUSE_ENABLED": "1", "META_MUSE_API_KEY": "meta-k", "META_MUSE_MODEL": "muse-ember-1.1", "OPENCODE_MODEL": ""}, clear=False):
            models_on, reason = ocr.select_best_models_runtime(avail, effective_mode="pr", openrouter_meta={}, use_llm_router=False)
        self.assertEqual(models_on[0], "meta/muse-ember-1.1")
        self.assertIn("Meta Muse", reason)
        self.assertIn("opencode/deepseek-v4.1-flash-free", models_on)

    def test_conflict_resolver_keeps_meta_muse_at_rank_zero_ahead_of_opencode(self):
        avail = ["opencode/deepseek-v4.1-flash-free", "openrouter/qwen/qwen3-coder:free"]
        with patch.dict(os.environ, {"META_MUSE_ENABLED": "1", "META_MUSE_API_KEY": "meta-k", "OPENCODE_MODEL": ""}, clear=False):
            models, _ = pcr.select_conflict_models_runtime(
                avail,
                pr_number="99",
                conflicted_files=["main.py", "free_ai_router.py"],
                state={},
                openrouter_meta={},
                use_llm_router=False,
            )
        self.assertEqual(models[0], "meta/muse-ember-1.1")
        self.assertEqual(models[1], "opencode/deepseek-v4.1-flash-free")

    @patch("opencode_reviewer._run_cmd")
    def test_run_opencode_with_fallback_injects_meta_config_and_falls_back_cleanly(self, mock_cmd):
        mock_cmd.side_effect = [
            MagicMock(returncode=1, stdout="", stderr="429 meta rate limit"),
            MagicMock(returncode=0, stdout='{"summary_it":"fallback ok"}', stderr=""),
        ]
        env = {
            "META_MUSE_ENABLED": "1",
            "META_MUSE_API_KEY": "meta-live-secret",
            "META_MUSE_MODEL": "muse-ember-1.1",
            "OPENCODE_MODEL": "",
        }
        state = {}
        with patch.dict(os.environ, env, clear=False):
            # Hermetic vs runner env: OPENCODE_CONFIG_CONTENT esportata dal
            # runner (es. con provider meta gia presente) non deve inquinare
            # l'asserzione sul fallback: la rimuoviamo dal contesto patchato.
            os.environ.pop("OPENCODE_CONFIG_CONTENT", None)
            ok, used, _out, _dur = ocr.run_opencode_with_fallback(
                "Review PR diff",
                ["opencode/deepseek-v4.1-flash-free"],
                "opencode",
                state=state,
                allow_gemini_fallback=False,
            )

        self.assertTrue(ok)
        self.assertEqual(used, "opencode/deepseek-v4.1-flash-free")
        self.assertEqual(mock_cmd.call_count, 2)

        # 1a chiamata: meta/muse-ember-1.1 con OPENCODE_CONFIG_CONTENT custom provider
        first_cmd = mock_cmd.call_args_list[0].args[0]
        first_env = mock_cmd.call_args_list[0].kwargs["env"]
        self.assertEqual(first_cmd[3], "meta/muse-ember-1.1")
        cfg = json.loads(first_env["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(cfg["provider"]["meta"]["npm"], "@ai-sdk/openai-compatible")
        self.assertEqual(cfg["provider"]["meta"]["options"]["baseURL"], "https://api.meta.ai/v1")
        self.assertEqual(cfg["provider"]["meta"]["options"]["apiKey"], "{env:META_MUSE_API_KEY}")
        self.assertIn("muse-ember-1.1", cfg["provider"]["meta"]["models"])

        # 2a chiamata: fallback OpenCode Zen senza config del provider meta.
        # Non assumere che OPENCODE_CONFIG_CONTENT sia assente: il runner può
        # esportarne una propria (es. OpenBot). Conta che non contenga meta.
        second_cmd = mock_cmd.call_args_list[1].args[0]
        second_env = mock_cmd.call_args_list[1].kwargs["env"]
        self.assertEqual(second_cmd[3], "opencode/deepseek-v4.1-flash-free")
        fallback_cfg = json.loads(second_env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        self.assertNotIn("meta", fallback_cfg.get("provider", {}))
        self.assertIn("meta/muse-ember-1.1", state["model_stats"])

    @patch("opencode_reviewer._run_cmd")
    def test_run_unit_tests_gate_disables_meta_muse_for_zero_tokens(self, mock_cmd):
        mock_cmd.return_value = MagicMock(returncode=0, stdout="OK", stderr="")
        with patch.dict(os.environ, {"META_MUSE_ENABLED": "1", "META_MUSE_API_KEY": "real-key"}, clear=False):
            ok, _ = ocr.run_unit_tests_gate()
        self.assertTrue(ok)
        gate_env = mock_cmd.call_args.kwargs["env"]
        self.assertEqual(gate_env["META_MUSE_ENABLED"], "0")
        self.assertEqual(gate_env["META_MUSE_API_KEY"], "")

    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "merged"))
    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "ok"))
    @patch("pr_merge_watcher.ocr.post_pr_comment")
    @patch("pr_merge_watcher.ocr.commit_and_push_pr_updates", return_value=(True, "pushed"))
    @patch("pr_merge_watcher.ocr.verify_and_self_heal_tests", return_value=(True, "ok", ["main.py"], False))
    @patch("pr_merge_watcher.pcr.find_remaining_conflict_markers", return_value=[])
    @patch("pr_merge_watcher.ocr.run_opencode_with_fallback", return_value=(True, "meta/muse-ember-1.1", '{"summary_it":"Fix PR applicata"}', 9.0))
    @patch("pr_merge_watcher.collect_pr_diagnostic_context", return_value=("DIFF", ["main.py"]))
    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_pr_merge_watcher_uses_meta_muse_first_when_enabled(
        self, mock_cmd, _diag, mock_oc, _markers, _verify, _push, _comment, _approve, _merge
    ):
        mock_cmd.return_value = MagicMock(returncode=0, stdout="", stderr="")
        pr = {"number": 55, "title": "Fix CI", "headRefName": "fix/ci", "baseRefName": "main", "url": ""}
        with patch.dict(os.environ, {"META_MUSE_ENABLED": "1", "META_MUSE_API_KEY": "meta-k", "OPENCODE_MODEL": ""}, clear=False):
            res = pmw.attempt_opencode_problem_fix(pr, "CI failed", {}, "opencode", ["opencode/deepseek-v4.1-flash-free"])
        self.assertTrue(res["merged"])
        self.assertEqual(res["used_model"], "meta/muse-ember-1.1")
        passed_models = mock_oc.call_args.args[1]
        self.assertEqual(passed_models[0], "meta/muse-ember-1.1")


if __name__ == "__main__":
    unittest.main()
