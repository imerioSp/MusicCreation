import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import opencode_reviewer as ocr
from api import opencode_commands as occ
from api import webhook as wh


class TestGeminiApiUrlAllowlist(unittest.TestCase):
    def test_accepts_official_https_endpoint(self):
        url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent"
        self.assertTrue(ocr._is_allowed_gemini_api_url(url))

    def test_rejects_other_scheme_host_userinfo_or_port(self):
        for url in (
            "http://generativelanguage.googleapis.com/v1beta/models/x:generateContent",
            "https://evil.example/v1beta/models/x:generateContent",
            "https://user:pass@generativelanguage.googleapis.com/v1beta/models/x:generateContent",
            "https://generativelanguage.googleapis.com:8443/v1beta/models/x:generateContent",
            "not a url",
        ):
            self.assertFalse(ocr._is_allowed_gemini_api_url(url), url)


class TestOpenCodeIntegration(unittest.TestCase):
    def setUp(self):
        allow = patch.object(ocr, "merge_allowed", return_value=True)
        allow.start()
        self.addCleanup(allow.stop)
        auto = patch.object(ocr, "AUTO_MERGE_PR", True)
        auto.start()
        self.addCleanup(auto.stop)
        self.client = wh.app.test_client()
        self._report_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._report_dir.cleanup)
        report_patcher = patch.object(
            ocr, "REPORT_FILE", str(Path(self._report_dir.name) / ".opencode_review_report.json")
        )
        report_patcher.start()
        self.addCleanup(report_patcher.stop)

    def test_select_free_review_models_prioritizes_free_and_openrouter_when_set(self):
        avail = ["opencode/big-pickle", "opencode/flint-v1.1-free", "opencode/deepseek-v4.1-flash-free", "openai/gpt-5", "openrouter/qwen/qwen3-coder:free"]
        with patch.dict(os.environ, {"OPENCODE_MODEL": "", "OPENROUTER_API_KEY": ""}):
            models = ocr.select_free_review_models(avail)
            self.assertIn(models[0], ("opencode/deepseek-v4.1-flash-free", "opencode/flint-v1.1-free"))
            self.assertIn("opencode/big-pickle", models)
            self.assertNotIn("openai/gpt-5", models)
            self.assertNotIn("openrouter/qwen/qwen3-coder:free", models)

        with patch.dict(os.environ, {"OPENCODE_MODEL": "", "OPENROUTER_API_KEY": "or-key"}):
            models_or = ocr.select_free_review_models(avail)
            self.assertIn("openrouter/qwen/qwen3-coder:free", models_or)

    @patch("opencode_reviewer._git_output")
    def test_get_unreviewed_commits_skips_bot_state_and_opencode_commits(self, mock_git):
        mock_git.side_effect = [
            "\n".join([
                "aaa1111\x1fbot\x1fOpenCode code review & fixes [opencode-review]",
                "bbb2222\x1fbot\x1fUpdate bot command usage [skip ci]",
                "ccc3333\x1fbot\x1fUpdate yt_audit_proposals.json",
                "ddd4444\x1fauthor\x1fFix youtube upload bug",
            ]),
            "yt_audit_proposals.json\nai_usage_log.json",
            "main.py\ntests/test_main.py",
        ]
        commits = ocr.get_unreviewed_commits("0000000")
        self.assertEqual(len(commits), 1)
        self.assertEqual(commits[0]["sha"], "ddd4444")
        self.assertEqual(commits[0]["code_files"], ["main.py", "tests/test_main.py"])

    def test_parse_report_and_build_telegram_card_with_options_and_custom_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep_path = Path(tmp) / ".opencode_review_report.json"
            rep_path.write_text(
                json.dumps({
                    "summary_it": "Risolti 2 bug in main.py.",
                    "applied_fixes": ["Chiusura sicura stream FFmpeg"],
                    "tests_reviewed": "Aggiunti 2 test",
                    "decision_proposals": [{
                        "title": "Caching metadati YouTube",
                        "context": "Possiamo ridurre le chiamate videos.list in 2 modi.",
                        "options": [
                            {"key": "A", "label": "Cache locale JSON", "description": "Zero dipendenze"},
                            {"key": "B", "label": "SQLite leggero", "description": "Query piu rapide"},
                        ],
                        "recommended": "A",
                    }],
                }),
                encoding="utf-8",
            )
            with patch.object(ocr, "REPORT_FILE", str(rep_path)):
                parsed = ocr.parse_review_report()

        self.assertEqual(len(parsed["decision_proposals"]), 1)
        prop = {"id": "oc_1700000000_1", **parsed["decision_proposals"][0]}
        html_txt, markup = ocr.build_proposal_telegram_card(prop)
        self.assertIn("oc_1700000000_1", html_txt)
        self.assertIn("consigliata", html_txt)
        cbs = [row[0]["callback_data"] for row in markup["inline_keyboard"]]
        self.assertEqual(cbs, [
            "oc_opt:oc_1700000000_1:A",
            "oc_opt:oc_1700000000_1:B",
            "oc_custom:oc_1700000000_1",
            "oc_skip:oc_1700000000_1",
        ])

    @patch("api.webhook.tg_post")
    @patch("api.opencode_commands._dispatch_opencode_workflow", return_value=(True, 204))
    def test_review_commands_incremental_all_and_custom(self, mock_disp, mock_tg):
        r1 = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/review"}})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(mock_disp.call_args.args[3]["mode"], "all")

        r2 = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/review all"}})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(mock_disp.call_args.args[3]["mode"], "all")

        r3 = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/opencode ottimizza i timeout HTTP"}})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(mock_disp.call_args.args[3]["mode"], "custom")
        self.assertIn("ottimizza i timeout HTTP", mock_disp.call_args.args[3]["custom_instruction"])

    @patch("api.webhook.tg_post")
    @patch("api.opencode_commands._dispatch_opencode_workflow", return_value=(True, 204))
    @patch("api.opencode_commands.requests.put")
    @patch("api.opencode_commands.requests.get")
    def test_callback_option_custom_forcereply_and_free_text_reply(self, mock_get, mock_put, mock_disp, mock_tg):
        # Mock lettura/scrittura opencode_review_proposals.json
        encoded = base64.b64encode(json.dumps([
            {"id": "oc_999_1", "status": "pending", "title": "Refactor retry"}
        ]).encode("utf-8")).decode("utf-8")
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {"content": encoded, "sha": "sha1"})
        mock_put.return_value = MagicMock(status_code=200)

        # 1) Tap su opzione B
        resp_opt = self.client.post("/api/webhook", json={
            "callback_query": {
                "id": "cb1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 55},
                "data": "oc_opt:oc_999_1:B",
            }
        })
        self.assertEqual(resp_opt.status_code, 200)
        self.assertEqual(mock_disp.call_args.args[3]["selected_option"], "B")

        # 2) Tap su "Istruzione personalizzata" -> apre ForceReply
        mock_tg.reset_mock()
        resp_cust = self.client.post("/api/webhook", json={
            "callback_query": {
                "id": "cb2",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 55},
                "data": "oc_custom:oc_999_1",
            }
        })
        self.assertEqual(resp_cust.status_code, 200)
        send_call = next(c for c in mock_tg.call_args_list if c.args[0] == "sendMessage")
        self.assertTrue(send_call.args[1]["reply_markup"]["force_reply"])
        self.assertIn("oc_999_1", send_call.args[1]["text"])

        # 3) Utente risponde nel campo aperto con istruzione libera
        mock_disp.reset_mock()
        resp_reply = self.client.post("/api/webhook", json={
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "Usa approccio A ma mantieni backoff esponenziale da 2s",
                "reply_to_message": {"text": "✍️ Campo aperto OpenCode — Proposta oc_999_1"},
            }
        })
        self.assertEqual(resp_reply.status_code, 200)
        self.assertEqual(mock_disp.call_args.args[3]["mode"], "apply")
        self.assertEqual(mock_disp.call_args.args[3]["proposal_id"], "oc_999_1")
        self.assertEqual(mock_disp.call_args.args[3]["selected_option"], "custom")
        self.assertIn("backoff esponenziale", mock_disp.call_args.args[3]["custom_instruction"])



    def test_runtime_selector_penalizes_recent_failures_and_promotes_healthy_models(self):
        from datetime import datetime, timezone
        now = datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc)
        avail = [
            "opencode/deepseek-v4.1-flash-free",
            "opencode/flint-v1.1-free",
            "opencode/big-pickle",
        ]
        state = {
            "model_stats": {
                "opencode/deepseek-v4.1-flash-free": {
                    "runs": 3, "successes": 1, "failures": 2, "tests_passed": 1,
                    "avg_duration_s": 120.0, "last_error_at": "2026-11-27T15:00:00+00:00",
                },
                "opencode/flint-v1.1-free": {
                    "runs": 3, "successes": 3, "failures": 0, "tests_passed": 3,
                    "avg_duration_s": 45.0, "last_error_at": "",
                },
            }
        }
        with patch.dict(os.environ, {"OPENCODE_MODEL": "", "OPENROUTER_API_KEY": ""}):
            models, reason = ocr.select_best_models_runtime(
                avail, effective_mode="incremental", state=state, openrouter_meta={}, use_llm_router=False, now_utc=now
            )
        self.assertEqual(models[0], "opencode/flint-v1.1-free")
        self.assertEqual(models[-1], "opencode/deepseek-v4.1-flash-free")
        self.assertTrue(len(reason) > 0)

    def test_runtime_selector_discovers_new_openrouter_coder_model_for_full_audit(self):
        from datetime import datetime, timezone
        avail = ["opencode/flint-v1.1-free", "openrouter/qwen/qwen3-coder-next:free"]
        or_meta = {
            "openrouter/qwen/qwen3-coder-next:free": {"context_length": 1_000_000, "name": "Qwen3 Coder Next (free)"}
        }
        with patch.dict(os.environ, {"OPENCODE_MODEL": "", "OPENROUTER_API_KEY": "or-live"}):
            # Quando OpenCode è sano ha priorità sulla code review, con OpenRouter subito in fallback
            models, _ = ocr.select_best_models_runtime(
                avail, effective_mode="all", context_chars=30000, state={}, openrouter_meta=or_meta, use_llm_router=False
            )
            self.assertEqual(models[0], "opencode/flint-v1.1-free")
            self.assertEqual(models[1], "openrouter/qwen/qwen3-coder-next:free")

            # Se OpenCode è in cooldown errore, il miglior modello OpenRouter free prende subito la testa
            now = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)
            st_fail = {
                "model_stats": {
                    "opencode/flint-v1.1-free": {
                        "runs": 2, "successes": 0, "failures": 2, "tests_passed": 0,
                        "avg_duration_s": 10.0, "last_error_at": "2026-11-27T20:30:00+00:00",
                    }
                }
            }
            models_fb, _ = ocr.select_best_models_runtime(
                avail, effective_mode="all", context_chars=30000, state=st_fail, openrouter_meta=or_meta, use_llm_router=False, now_utc=now
            )
            self.assertEqual(models_fb[0], "openrouter/qwen/qwen3-coder-next:free")

    def test_record_model_outcome_tracks_success_and_error_timestamps(self):
        st = {}
        ocr.record_model_outcome(st, "opencode/flint-v1.1-free", ok=True, tests_ok=True, duration_s=40.0)
        ocr.record_model_outcome(st, "opencode/flint-v1.1-free", ok=False, tests_ok=False, duration_s=10.0, error_msg="429")
        rec = st["model_stats"]["opencode/flint-v1.1-free"]
        self.assertEqual(rec["runs"], 2)
        self.assertEqual(rec["successes"], 1)
        self.assertEqual(rec["failures"], 1)
        self.assertEqual(rec["tests_passed"], 1)
        self.assertAlmostEqual(rec["avg_duration_s"], 25.0)
        self.assertTrue(bool(rec["last_error_at"]))


    def test_interleave_by_provider_alternates_opencode_and_openrouter(self):
        seq = [
            "opencode/deepseek-v4.1-flash-free",
            "opencode/flint-v1.1-free",
            "openrouter/qwen/qwen3-coder:free",
            "openrouter/deepseek/deepseek-r1:free",
        ]
        res = ocr.interleave_by_provider(seq)
        self.assertEqual(res[0].split("/")[0], "opencode")
        self.assertEqual(res[1].split("/")[0], "openrouter")
        self.assertEqual(res[2].split("/")[0], "opencode")
        self.assertEqual(res[3].split("/")[0], "openrouter")


    @patch("api.webhook.tg_post")
    @patch("api.opencode_commands._dispatch_opencode_workflow", return_value=(True, 204))
    def test_review_pr_command_dispatches_pr_mode(self, mock_disp, mock_tg):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/review pr #17"}})
        self.assertEqual(resp.status_code, 200)
        inputs = mock_disp.call_args.args[3]
        self.assertEqual(inputs["mode"], "pr")
        self.assertEqual(inputs["pr_number"], "17")

    @patch("opencode_reviewer._git_output")
    def test_build_pr_diff_context_filters_only_code_files(self, mock_git):
        mock_git.side_effect = [
            "abc1234",
            "main.py\nhistory.json\ntests/test_main.py",
            "a1b2c3d Fix retry logic",
            "diff --git a/main.py b/main.py\n+retry = 3",
        ]
        ctx, files = ocr.build_pr_diff_context(base_ref="main", pr_number="12")
        self.assertEqual(files, ["main.py", "tests/test_main.py"])
        self.assertIn("PULL REQUEST #12", ctx)
        self.assertIn("+retry = 3", ctx)

    @patch("opencode_reviewer.merge_pull_request", return_value=(True, "merged"))
    @patch("opencode_reviewer.approve_pull_request", return_value=(True, "PR approvata"))
    @patch("opencode_reviewer.post_pr_comment")
    @patch("opencode_reviewer.commit_and_push_pr_updates", return_value=(True, "push ok"))
    @patch("opencode_reviewer.verify_and_self_heal_tests", return_value=(True, "ok", ["main.py"], False))
    @patch("opencode_reviewer.parse_review_report", return_value={"summary_it": "Fix applicato alla PR", "applied_fixes": ["Fix edge case"], "structure_findings": ["Accorpare tiny_helper.py in core_utils.py"], "tests_reviewed": "OK", "decision_proposals": []})
    @patch("opencode_reviewer.run_opencode_with_fallback", return_value=(True, "opencode/deepseek-v4.1-flash-free", "ok", 12.0))
    @patch("opencode_reviewer.build_pr_diff_context", return_value=("PR DIFF", ["main.py"]))
    @patch("opencode_reviewer.resolve_pr_conflicts_if_needed", return_value=(False, True, ""))
    @patch("opencode_reviewer.get_head_subject", return_value="feat: add helper")
    def test_run_pr_review_cycle_applies_fix_pushes_and_merges(
        self, _subj, _conf, _diff, _run, _parse, _verify, mock_push, mock_comment, _approve, mock_merge
    ):
        state = {}
        with patch.dict(os.environ, {"TESTING": "1", "OPENCODE_LLM_ROUTER": "0", "OPENROUTER_API_KEY": ""}):
            res = ocr.run_pr_review_cycle("12", "opencode/audit-1", "main", state, "opencode", ["opencode/deepseek-v4.1-flash-free"])
        self.assertTrue(res["merged"])
        self.assertTrue(res["tests_ok"])
        mock_push.assert_called_once_with("opencode/audit-1", "12")
        mock_comment.assert_called_once()
        self.assertIn("Accorpare tiny_helper.py in core_utils.py", mock_comment.call_args.args[1])
        mock_merge.assert_called_once_with("12")


    @patch("opencode_reviewer.time.sleep")
    @patch("opencode_reviewer._run_cmd")
    @patch("opencode_reviewer.get_pr_status")
    def test_merge_pull_request_waits_for_ci_and_merges_without_automerge(self, mock_status, mock_cmd, _sleep):
        mock_status.side_effect = [
            {"state": "OPEN", "mergeStateStatus": "BEHIND", "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]},
            {
                "state": "OPEN",
                "mergeStateStatus": "BLOCKED",
                "statusCheckRollup": [
                    {"name": "Run Unit Tests", "status": "IN_PROGRESS", "conclusion": ""},
                    {"name": "OpenCode PR Review", "status": "IN_PROGRESS", "conclusion": ""},
                ],
            },
            {
                "state": "OPEN",
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": [
                    {"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                    {"name": "OpenCode PR Review", "status": "IN_PROGRESS", "conclusion": ""},
                ],
            },
        ]
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="updated", stderr=""),  # gh pr update-branch
            MagicMock(returncode=0, stdout="merged", stderr=""),   # gh pr merge --squash --delete-branch
        ]
        ok, msg = ocr.merge_pull_request("42", max_wait_s=30, poll_interval_s=5)
        self.assertTrue(ok)
        self.assertEqual(mock_cmd.call_args_list[0].args[0][:3], ["gh", "pr", "update-branch"])
        self.assertEqual(mock_cmd.call_args_list[1].args[0], ["gh", "pr", "merge", "42", "--squash", "--delete-branch"])

    @patch("opencode_reviewer.merge_pull_request", return_value=(True, "merged"))
    @patch("opencode_reviewer._run_cmd")
    def test_reconcile_stale_opencode_prs_merges_clean_and_closes_old_dirty(self, mock_cmd, mock_merge):
        mock_cmd.side_effect = [
            MagicMock(
                returncode=0,
                stdout=json.dumps([
                    {"number": 10, "headRefName": "opencode/all-1", "updatedAt": "2026-11-27T10:00:00Z", "mergeStateStatus": "CLEAN"},
                    {"number": 11, "headRefName": "opencode/all-old", "updatedAt": "2026-10-01T10:00:00Z", "mergeStateStatus": "DIRTY"},
                    {"number": 12, "headRefName": "feature/human", "updatedAt": "2026-10-01T10:00:00Z", "mergeStateStatus": "DIRTY"},
                ]),
                stderr="",
            ),
            MagicMock(returncode=0, stdout="closed", stderr=""),
        ]
        acts = ocr.reconcile_stale_opencode_prs(max_age_days=7)
        self.assertEqual(len(acts), 2)
        mock_merge.assert_called_once_with("10")
        self.assertEqual(mock_cmd.call_args_list[1].args[0][:4], ["gh", "pr", "close", "11"])

    @patch("opencode_reviewer.time.sleep")
    @patch("opencode_reviewer._run_cmd")
    @patch("opencode_reviewer.get_pr_status")
    def test_merge_pull_request_aborts_on_failed_ci(self, mock_status, mock_cmd, _sleep):
        mock_status.return_value = {
            "state": "OPEN",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [
                {"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "FAILURE"},
            ],
        }
        ok, msg = ocr.merge_pull_request("42")
        self.assertFalse(ok)
        self.assertIn("falliti", msg)
        mock_cmd.assert_not_called()

    @patch("opencode_reviewer.time.sleep")
    @patch("opencode_reviewer._run_cmd")
    @patch("opencode_reviewer.get_pr_status")
    def test_merge_pull_request_does_not_merge_when_ci_still_pending_after_timeout(self, mock_status, mock_cmd, _sleep):
        mock_status.return_value = {
            "state": "OPEN",
            "mergeStateStatus": "BLOCKED",
            "statusCheckRollup": [
                {"name": "Run Unit Tests", "status": "IN_PROGRESS", "conclusion": ""},
            ],
        }
        ok, msg = ocr.merge_pull_request("42", max_wait_s=10, poll_interval_s=5)
        self.assertFalse(ok)
        self.assertIn("ancora in corso", msg)
        mock_cmd.assert_not_called()

    @patch("opencode_reviewer.time.sleep")
    @patch("opencode_reviewer._run_cmd")
    @patch("opencode_reviewer.get_pr_status", return_value={})
    def test_merge_pull_request_aborts_when_status_unavailable(self, _status, mock_cmd, _sleep):
        ok, msg = ocr.merge_pull_request("42", max_wait_s=2, poll_interval_s=1)
        self.assertFalse(ok)
        self.assertIn("stato", msg)
        mock_cmd.assert_not_called()

    @patch("opencode_reviewer._run_cmd")
    @patch("opencode_reviewer.get_pr_status", return_value={"state": "OPEN", "mergeStateStatus": "DIRTY", "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]})
    def test_merge_pull_request_aborts_on_dirty_conflict(self, _status, mock_cmd):
        ok, msg = ocr.merge_pull_request("42")
        self.assertFalse(ok)
        self.assertIn("conflitto", msg)
        mock_cmd.assert_not_called()

    @patch("opencode_reviewer.merge_pull_request", return_value=(False, "CI ancora in corso"))
    @patch("opencode_reviewer._run_cmd")
    def test_reconcile_stale_opencode_prs_does_not_close_non_conflicting_on_merge_failure(self, mock_cmd, mock_merge):
        mock_cmd.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps([
                {"number": 20, "headRefName": "opencode/all-old", "updatedAt": "2026-10-01T10:00:00Z", "mergeStateStatus": "CLEAN"},
            ]),
            stderr="",
        )
        acts = ocr.reconcile_stale_opencode_prs(max_age_days=7)
        self.assertEqual(acts, [])
        mock_merge.assert_called_once_with("20")
        self.assertEqual(mock_cmd.call_count, 1)


    def test_analyze_repo_structure_detects_orphans_merge_candidates_and_protected_entrypoints(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / ".git").mkdir()
            (root / "node_modules").mkdir()
            (root / ".github" / "workflows" / "run.yml").write_text("run: python main.py\n", encoding="utf-8")
            (root / "main.py").write_text("import tiny_helper\nprint(tiny_helper.ping())\n", encoding="utf-8")
            (root / "tiny_helper.py").write_text("def ping():\n    return 'ok'\n", encoding="utf-8")
            (root / "dead_unused_module.py").write_text("def unused():\n    return 1\n", encoding="utf-8")
            (root / "old_backup.tmp").write_text("temp", encoding="utf-8")
            (root / ".git" / "ignored.tmp").write_text("temp", encoding="utf-8")
            (root / "node_modules" / "dep.py").write_text("import main\n", encoding="utf-8")
            (root / "history.json").write_text("[]", encoding="utf-8")
            (root / "tests" / "test_main.py").write_text("import main\n", encoding="utf-8")

            st = ocr.analyze_repo_structure(root)
            self.assertIn("main.py", st["protected_entrypoints"])
            orphan_names = [o["file"] for o in st["orphan_candidates"]]
            merge_names = [m["file"] for m in st["merge_candidates"]]
            self.assertIn("dead_unused_module.py", orphan_names)
            self.assertNotIn("main.py", orphan_names)
            self.assertIn("tiny_helper.py", merge_names)
            self.assertIn("old_backup.tmp", st["stray_files"])
            self.assertNotIn(".git/ignored.tmp", st["stray_files"])
            self.assertEqual(st["total_py_count"], 3)
            self.assertEqual(st["root_json_count"], 1)

            rep = ocr.build_repo_structure_report(root)
            self.assertIn("dead_unused_module.py", rep)
            self.assertIn("tiny_helper.py", rep)
            self.assertIn("main.py", rep)

    def test_build_review_prompt_and_parse_report_include_structure_audit(self):
        prompt_all = ocr.build_review_prompt("all")
        self.assertIn("DIAGNOSTICA STRUTTURA REPOSITORY", prompt_all)
        self.assertIn("VERIFICA DETTAGLIATA STRUTTURA FILE", prompt_all)
        self.assertIn("structure_findings", prompt_all)

        prompt_pr = ocr.build_review_prompt("pr", pr_context="DIFF PR")
        self.assertIn("STRUTTURA DEI FILE", prompt_pr)

        parsed = ocr.parse_review_report(
            '{"summary_it":"Audit ok","applied_fixes":["Fix A"],"structure_findings":["Accorpare tiny_helper.py in core_utils.py"],"tests_reviewed":"OK","decision_proposals":[]}'
        )
        self.assertEqual(parsed["structure_findings"], ["Accorpare tiny_helper.py in core_utils.py"])


    @patch("opencode_reviewer.verify_and_self_heal_tests", return_value=(True, "ok", ["core_utils.py"], False))
    @patch("opencode_reviewer.run_opencode_with_fallback", return_value=(True, "opencode/deepseek-v4.1-flash-free", "ok", 9.0))
    def test_auto_apply_recommended_proposals_applies_recommended_option_without_waiting(self, mock_run, _verify):
        props = [
            {
                "title": "Unifica helper JSON",
                "context": "Riduci duplicazione tra moduli",
                "options": [
                    {"key": "A", "label": "Sposta in core_utils", "description": "Più semplice"},
                    {"key": "B", "label": "Crea nuovo package", "description": "Più verboso"},
                ],
                "recommended": "A",
            }
        ]
        state = {}
        applied, failed, changed = ocr.auto_apply_recommended_proposals(
            props,
            used_model="opencode/deepseek-v4.1-flash-free",
            free_models=["opencode/deepseek-v4.1-flash-free"],
            opencode_bin="opencode",
            state=state,
            commit_each_on_branch=False,
        )
        self.assertEqual(len(applied), 1)
        self.assertEqual(failed, [])
        self.assertEqual(applied[0]["status"], "auto_applied")
        self.assertEqual(applied[0]["selected_option"], "A")
        self.assertEqual(changed, ["core_utils.py"])
        self.assertIn("OPZIONE SCELTA DALL'UTENTE: A", mock_run.call_args.args[0])

    @patch("opencode_reviewer.rollback_working_tree_code")
    @patch("opencode_reviewer.run_opencode_with_fallback", return_value=(False, "", "boom", 1.0))
    def test_auto_apply_rolls_back_failed_run_when_committing_on_branch(self, _run, mock_rollback):
        props = [
            {
                "title": "Proposta fallita",
                "context": "ctx",
                "options": [
                    {"key": "A", "label": "A", "description": ""},
                    {"key": "B", "label": "B", "description": ""},
                ],
                "recommended": "A",
            }
        ]
        applied, failed, changed = ocr.auto_apply_recommended_proposals(
            props,
            used_model="m",
            free_models=["m"],
            opencode_bin="opencode",
            state={},
            commit_each_on_branch=True,
        )
        self.assertEqual(applied, [])
        self.assertEqual(len(failed), 1)
        self.assertEqual(changed, [])
        mock_rollback.assert_called_once()

    @patch("opencode_reviewer._run_cmd", return_value=MagicMock(returncode=0, stdout="", stderr=""))
    @patch("opencode_reviewer._ensure_git_identity")
    @patch("opencode_reviewer.verify_and_self_heal_tests", return_value=(True, "ok", ["core_utils.py"], False))
    @patch("opencode_reviewer.run_opencode_with_fallback", return_value=(True, "m", "ok", 1.0))
    def test_auto_apply_commit_uses_custom_tag(self, _run, _verify, _ident, mock_cmd):
        props = [
            {
                "title": "Tag commit",
                "context": "ctx",
                "options": [
                    {"key": "A", "label": "A", "description": ""},
                    {"key": "B", "label": "B", "description": ""},
                ],
                "recommended": "A",
            }
        ]
        ocr.auto_apply_recommended_proposals(
            props,
            used_model="m",
            free_models=["m"],
            opencode_bin="opencode",
            state={},
            commit_each_on_branch=True,
            commit_tag="[opencode-pr-review]",
        )
        commit_calls = [
            c for c in mock_cmd.call_args_list
            if c.args and list(c.args[0][:2]) == ["git", "commit"]
        ]
        self.assertEqual(len(commit_calls), 1)
        self.assertIn("[opencode-pr-review]", commit_calls[0].args[0][-1])

    @patch("opencode_reviewer.merge_pull_request", return_value=(True, "merged"))
    @patch("opencode_reviewer.approve_pull_request", return_value=(True, "approved"))
    @patch("opencode_reviewer.post_pr_comment")
    @patch("opencode_reviewer.run_unit_tests_gate", return_value=(True, "OK"))
    @patch("opencode_reviewer.verify_and_self_heal_tests", return_value=(True, "ok", [], False))
    @patch("opencode_reviewer.parse_review_report", return_value={"summary_it": "PR pronta", "applied_fixes": [], "structure_findings": [], "tests_reviewed": "OK", "decision_proposals": []})
    @patch("opencode_reviewer.run_opencode_with_fallback", return_value=(True, "opencode/deepseek-v4.1-flash-free", "ok", 8.0))
    @patch("opencode_reviewer.build_pr_diff_context", return_value=("PR DIFF", ["main.py"]))
    @patch("opencode_reviewer.resolve_pr_conflicts_if_needed", return_value=(True, True, "Conflitti risolti"))
    @patch("opencode_reviewer.get_head_subject", return_value="feat: update")
    def test_run_pr_review_cycle_resolves_conflicts_approves_and_merges(
        self, _subj, mock_conf, _diff, _run, _parse, _verify, _gate, _comment, mock_approve, mock_merge
    ):
        with patch.dict(os.environ, {"TESTING": "1", "OPENCODE_LLM_ROUTER": "0", "OPENROUTER_API_KEY": ""}):
            res = ocr.run_pr_review_cycle("55", "feat/x", "main", {}, "opencode", ["opencode/deepseek-v4.1-flash-free"])
        self.assertTrue(res["conflicts_resolved"])
        self.assertTrue(res["approved"])
        self.assertTrue(res["merged"])
        mock_conf.assert_called_once()
        mock_approve.assert_called_once()
        mock_merge.assert_called_once_with("55")

class TestDirectGeminiApiFallback(unittest.TestCase):
    def setUp(self):
        self._report_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._report_dir.cleanup)
        report_patcher = patch.object(
            ocr, "REPORT_FILE", str(Path(self._report_dir.name) / ".opencode_review_report.json")
        )
        report_patcher.start()
        self.addCleanup(report_patcher.stop)

    @staticmethod
    def _gemini_response(text: str | None):
        parts = [{"text": text}] if text is not None else []
        payload = {"candidates": [{"content": {"parts": parts}}]}
        raw = json.dumps(payload).encode("utf-8")

        class _Resp:
            def read(self):
                return raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return _Resp()

    def test_never_passes_gemini_into_opencode_cli_and_uses_direct_gemini_api(self):
        import subprocess
        import urllib.request

        cli_calls = []

        def fake_run_cmd(cmd, timeout=60, env=None):
            cli_calls.append((list(cmd), dict(env or {})))
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="rate limited")

        seen_urls = []

        def fake_urlopen(req, timeout=90):
            seen_urls.append(req.full_url)
            report = {
                "summary_it": "Review completata via API diretta Gemini",
                "applied_fixes": [],
                "structure_findings": [],
                "tests_reviewed": "OK",
                "decision_proposals": [],
            }
            return self._gemini_response(json.dumps(report))

        with patch.dict(
            os.environ,
            {
                "GOOGLE_API_KEY": "fake-google-key",
                "GEMINI_API_KEY": "fake-google-key",
                "OPENCODE_ALLOW_GEMINI_FALLBACK_IN_TEST": "1",
            },
            clear=False,
        ):
            with patch.object(ocr, "_run_cmd", side_effect=fake_run_cmd), \
                 patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
                ok, used, _out, _dur = ocr.run_opencode_with_fallback(
                    "Fai code review",
                    ["opencode/deepseek-v4.1-flash-free", "google/gemini-3.8-flash"],
                    "opencode",
                    allow_gemini_fallback=True,
                )

        self.assertTrue(ok)
        self.assertEqual(used, "gemini-api/gemini-3.1-flash-lite")
        self.assertEqual(len(cli_calls), 1)
        self.assertNotIn("gemini", " ".join(cli_calls[0][0]).lower())
        self.assertNotIn("GEMINI_API_KEY", cli_calls[0][1])
        self.assertTrue(
            any("generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent" in u for u in seen_urls)
        )
        self.assertTrue(os.path.exists(ocr.REPORT_FILE))

    def test_empty_gemini_response_records_failure_and_keeps_cli_error(self):
        import subprocess
        import urllib.request

        state = {"model_stats": {}}
        with patch.dict(
            os.environ,
            {"GOOGLE_API_KEY": "fake-google-key", "OPENCODE_ALLOW_GEMINI_FALLBACK_IN_TEST": "1"},
            clear=False,
        ), \
             patch.object(
                 ocr,
                 "_run_cmd",
                 return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="429 cli"),
             ), \
             patch.object(
                 urllib.request,
                 "urlopen",
                 return_value=self._gemini_response(None),
             ):
            ok, used, err, _dur = ocr.run_opencode_with_fallback(
                "Fai code review",
                ["opencode/deepseek-v4.1-flash-free"],
                "opencode",
                state=state,
                allow_gemini_fallback=True,
            )

        self.assertFalse(ok)
        self.assertEqual(used, "")
        self.assertIn("429 cli", err)
        rec = state["model_stats"]["gemini-api/gemini-3.1-flash-lite"]
        self.assertEqual(rec["failures"], 1)
        self.assertIn("risposta vuota", rec["last_error"])


if __name__ == "__main__":
    unittest.main()
