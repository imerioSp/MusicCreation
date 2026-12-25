import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import pr_merge_watcher as pmw


def _pr(number: int, **overrides) -> dict:
    data = {
        "number": number,
        "title": f"PR {number}",
        "headRefName": f"feat/pr-{number}",
        "baseRefName": "main",
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        "url": f"https://github.com/x/y/pull/{number}",
    }
    data.update(overrides)
    return data


class TestPrMergeWatcher(unittest.TestCase):
    @patch("pr_merge_watcher.time.sleep")
    @patch("pr_merge_watcher._refresh_pr_details")
    @patch("pr_merge_watcher._update_branch_if_behind", return_value=(True, "branch aggiornato"))
    @patch("pr_merge_watcher.ocr._inspect_other_ci_checks", return_value=([], []))
    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "approved"))
    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "merged"))
    def test_behind_branch_sleeps_and_then_merges(
        self, _mock_merge, _mock_approve, _mock_ci, _mock_update, mock_details, mock_sleep
    ):
        mock_details.return_value = _pr(42, mergeStateStatus="CLEAN")
        res = pmw.process_single_pr(_pr(42, mergeStateStatus="BEHIND"), {}, "", [])
        mock_sleep.assert_called_once_with(10)
        self.assertEqual(res["action"], "merged")

    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "PR mergiata su main"))
    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "approved"))
    def test_process_single_pr_merges_ready_pr(self, mock_approve, mock_merge):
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
    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "approved"))
    @patch("pr_merge_watcher.pcr.resolve_single_pr_conflict")
    def test_process_single_pr_invokes_conflict_resolver_when_conflicting(self, mock_resolve, mock_approve, mock_merge):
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

    @patch("pr_merge_watcher.attempt_opencode_problem_fix")
    @patch("pr_merge_watcher.ocr.merge_pull_request")
    @patch("pr_merge_watcher.ocr._inspect_other_ci_checks", return_value=(True, []))
    def test_process_single_pr_skips_fix_when_ci_is_pending(self, _checks, mock_merge, mock_fix):
        res = pmw.process_single_pr(_pr(40, mergeStateStatus="BLOCKED"), {}, "opencode", [])
        self.assertEqual(res["action"], "checks_pending")
        self.assertFalse(res["merged"])
        mock_merge.assert_not_called()
        mock_fix.assert_not_called()

    @patch("pr_merge_watcher.attempt_opencode_problem_fix")
    @patch("pr_merge_watcher.ocr.merge_pull_request")
    @patch("pr_merge_watcher.ocr._inspect_other_ci_checks", return_value=(False, []))
    def test_process_single_pr_skips_fix_when_merge_state_unknown(self, _checks, mock_merge, mock_fix):
        res = pmw.process_single_pr(
            _pr(41, mergeable="UNKNOWN", mergeStateStatus="UNKNOWN", statusCheckRollup=[]), {}, "opencode", []
        )
        self.assertEqual(res["action"], "checks_pending")
        mock_merge.assert_not_called()
        mock_fix.assert_not_called()

    @patch("pr_merge_watcher.attempt_opencode_problem_fix")
    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "approved"))
    @patch(
        "pr_merge_watcher.ocr.merge_pull_request",
        return_value=(False, "CI ancora in corso dopo 90s: merge rinviato"),
    )
    @patch("pr_merge_watcher.ocr._inspect_other_ci_checks", return_value=(False, []))
    def test_process_single_pr_returns_pending_when_merge_times_out_on_ci(self, _checks, _merge, _approve, mock_fix):
        res = pmw.process_single_pr(_pr(42), {}, "opencode", [])
        self.assertEqual(res["action"], "checks_pending")
        self.assertIn("CI ancora in corso", res["detail"])
        mock_fix.assert_not_called()

    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_list_pending_prs_filters_draft_fork_and_refreshes_unknown(self, mock_cmd):
        list_payload = [
            _pr(1),
            _pr(2, isDraft=True),
            _pr(3, isCrossRepository=True),
            _pr(4, mergeable="UNKNOWN", mergeStateStatus="UNKNOWN"),
        ]
        view_payload = {
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [{"name": "Run Unit Tests", "status": "COMPLETED", "conclusion": "SUCCESS"}],
        }
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout=json.dumps(list_payload), stderr=""),
            MagicMock(returncode=0, stdout=json.dumps(view_payload), stderr=""),
        ]
        prs = pmw.list_pending_prs()
        self.assertEqual([p["number"] for p in prs], [1, 4])
        self.assertEqual(prs[1]["mergeable"], "MERGEABLE")
        self.assertEqual(prs[1]["mergeStateStatus"], "CLEAN")
        self.assertEqual(len(prs[1]["statusCheckRollup"]), 1)

    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_list_pending_prs_reads_explicit_target_pr(self, mock_cmd):
        mock_cmd.return_value = MagicMock(returncode=0, stdout=json.dumps(_pr(55)), stderr="")
        prs = pmw.list_pending_prs(target_pr_number="55")
        self.assertEqual([p["number"] for p in prs], [55])
        args = mock_cmd.call_args.args[0]
        self.assertEqual(args[:4], ["gh", "pr", "view", "55"])

    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_list_pending_prs_skips_closed_and_non_numeric_numbers(self, mock_cmd):
        bad_number = _pr(3)
        bad_number["number"] = "feat/x"
        payload = [_pr(1, state="MERGED"), _pr(2, state="CLOSED"), bad_number, _pr(4)]
        mock_cmd.return_value = MagicMock(returncode=0, stdout=json.dumps(payload), stderr="")
        prs = pmw.list_pending_prs()
        self.assertEqual([p["number"] for p in prs], [4])

    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_list_pending_prs_returns_empty_on_gh_failure(self, mock_cmd):
        mock_cmd.return_value = MagicMock(returncode=1, stdout="", stderr="boom")
        self.assertEqual(pmw.list_pending_prs(), [])
        self.assertEqual(pmw.list_pending_prs(target_pr_number="9"), [])

    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_list_pending_prs_respects_max_limit(self, mock_cmd):
        mock_cmd.return_value = MagicMock(returncode=0, stdout=json.dumps([_pr(1), _pr(2), _pr(3)]), stderr="")
        with patch.object(pmw, "MAX_PRS_PER_RUN", 2):
            prs = pmw.list_pending_prs()
        self.assertEqual([p["number"] for p in prs], [1, 2])

    def test_parse_problem_resolution_report_reads_file_and_normalizes_string_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / ".opencode_review_report.json"
            report.write_text(
                json.dumps(
                    {
                        "summary_it": "Fix applicata",
                        "problem_explanation_it": "Mancava un import",
                        "manual_action_steps": "Esegui il merge manuale",
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(pmw.ocr, "REPORT_FILE", str(report)):
                parsed = pmw.parse_problem_resolution_report()
        self.assertEqual(parsed["summary_it"], "Fix applicata")
        self.assertEqual(parsed["problem_explanation_it"], "Mancava un import")
        self.assertEqual(parsed["manual_action_steps"], ["Esegui il merge manuale"])
        self.assertFalse(parsed["resolved_automatically"])

    def test_parse_problem_resolution_report_falls_back_to_stdout_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            stdout = (
                'ecco il report: {"summary_it": "Sintesi", "problem_explanation_it": "Blocco", '
                '"manual_action_steps": ["Passo A", "Passo B"], "resolved_automatically": true}'
            )
            with patch.object(pmw.ocr, "REPORT_FILE", str(missing)):
                parsed = pmw.parse_problem_resolution_report(stdout)
        self.assertEqual(parsed["summary_it"], "Sintesi")
        self.assertEqual(parsed["manual_action_steps"], ["Passo A", "Passo B"])
        self.assertTrue(parsed["resolved_automatically"])

    def test_build_default_manual_guide_selects_category_and_truncates(self):
        ci_steps = pmw.build_default_manual_guide(_pr(50), "check CI falliti: Run Unit Tests")
        self.assertTrue(any("Checks" in s for s in ci_steps))

        perm_steps = pmw.build_default_manual_guide(_pr(51), "errore 403 protected branch")
        self.assertTrue(any("Workflow permissions" in s for s in perm_steps))

        generic_steps = pmw.build_default_manual_guide(_pr(52), "stato merge=BLOCKED")
        self.assertTrue(any("Apri la PR #52" in s for s in generic_steps))

        extra = [f"passo {i}" for i in range(12)]
        self.assertEqual(pmw.build_default_manual_guide(_pr(53), "x", extra), extra[:8])

    @patch("pr_merge_watcher.ocr.build_pr_diff_context", return_value=("DIFF", ["a.py"]))
    def test_collect_pr_diagnostic_context_reports_failed_checks(self, _diff):
        pr = _pr(
            95,
            statusCheckRollup=[
                {"name": "Tests", "status": "COMPLETED", "conclusion": "FAILURE"},
                {"name": "Lint", "context": "Lint", "state": "ERROR"},
                {"name": "Skip", "status": "IN_PROGRESS"},
                "non-dict",
            ],
        )
        ctx, files = pmw.collect_pr_diagnostic_context(pr, "blocco noto")
        self.assertIn("CHECK FALLITI:", ctx)
        self.assertIn("Tests (FAILURE)", ctx)
        self.assertIn("Lint (ERROR)", ctx)
        self.assertNotIn("Skip", ctx)
        self.assertIn("DIFF", ctx)
        self.assertEqual(files, ["a.py"])

    def test_format_telegram_report_escapes_html_and_handles_pending(self):
        results = [
            {
                "pr_number": 60,
                "action": "checks_pending",
                "merged": False,
                "detail": "attesa <script>",
                "url": "https://github.com/x/y/pull/60?a=1&b=2",
            },
            {
                "pr_number": 61,
                "action": "needs_manual_action",
                "merged": False,
                "detail": "problema <b>grave</b>",
                "manual_steps": ["fixa <main.py>"],
                "url": "",
            },
            {
                "pr_number": 62,
                "action": "conflict_resolved",
                "merged": False,
                "detail": "conflitti ok",
                "url": "",
            },
        ]
        msg = pmw.format_telegram_report(results)
        self.assertIn("check in corso", msg)
        self.assertIn("attesa &lt;script&gt;", msg)
        self.assertIn("a=1&amp;b=2", msg)
        self.assertIn("problema &lt;b&gt;grave&lt;/b&gt;", msg)
        self.assertIn("fixa &lt;main.py&gt;", msg)
        self.assertIn("conflitti risolti", msg)
        self.assertNotIn("<script>", msg)

    def test_format_telegram_report_respects_message_size_budget(self):
        results = [
            {
                "pr_number": 100 + i,
                "action": "needs_manual_action",
                "merged": False,
                "detail": "x" * 400,
                "manual_steps": ["passo " + ("y" * 220)] * 6,
                "url": "",
            }
            for i in range(10)
        ]
        msg = pmw.format_telegram_report(results)
        self.assertLessEqual(len(msg), 3950)
        self.assertIn("omesse per limite", msg)

    @patch("pr_merge_watcher.ocr.approve_pull_request", return_value=(True, "approved"))
    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(True, "PR mergiata"))
    @patch("pr_merge_watcher.ocr.post_pr_comment")
    @patch("pr_merge_watcher.ocr.commit_and_push_pr_updates", return_value=(True, "push ok"))
    @patch("pr_merge_watcher.ocr.record_model_outcome")
    @patch("pr_merge_watcher.ocr.verify_and_self_heal_tests", return_value=(True, "ok", ["main.py"], False))
    @patch("pr_merge_watcher.ocr.get_modified_code_files", return_value=[])
    @patch("pr_merge_watcher.pcr.find_remaining_conflict_markers", return_value=[])
    @patch("pr_merge_watcher.ocr._cleanup_report_file")
    @patch(
        "pr_merge_watcher.parse_problem_resolution_report",
        return_value={
            "summary_it": "Risolto import mancante",
            "applied_fixes": [],
            "tests_reviewed": "OK",
            "resolved_automatically": True,
            "problem_explanation_it": "",
            "manual_action_steps": [],
        },
    )
    @patch("pr_merge_watcher.ocr.run_opencode_with_fallback", return_value=(True, "m/free", "ok", 4.0))
    @patch("pr_merge_watcher.ocr.select_best_models_runtime", return_value=(["m/free"], "reason"))
    @patch("pr_merge_watcher.collect_pr_diagnostic_context", return_value=("diag", ["main.py"]))
    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_attempt_opencode_problem_fix_pushes_and_merges(
        self,
        mock_cmd,
        _diag,
        _select,
        _run,
        _parse,
        _cleanup,
        mock_markers,
        _modified,
        _verify,
        _record,
        mock_push,
        mock_comment,
        mock_merge, _mock_approve,
    ):
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]
        res = pmw.attempt_opencode_problem_fix(_pr(70), "check CI falliti: test", {}, "opencode", ["m/free"])
        self.assertTrue(res["fixed"])
        self.assertTrue(res["merged"])
        self.assertEqual(res["used_model"], "m/free")
        mock_markers.assert_called_once_with(["main.py"])
        mock_push.assert_called_once_with("feat/pr-70", "70")
        mock_comment.assert_called_once()
        mock_merge.assert_called_once_with("70")

    @patch("pr_merge_watcher.ocr.rollback_working_tree_code")
    @patch("pr_merge_watcher.ocr.get_modified_code_files", return_value=["nuovo.py"])
    @patch("pr_merge_watcher.pcr.find_remaining_conflict_markers", return_value=["nuovo.py"])
    @patch("pr_merge_watcher.ocr._cleanup_report_file")
    @patch(
        "pr_merge_watcher.parse_problem_resolution_report",
        return_value={
            "summary_it": "Parziale",
            "applied_fixes": [],
            "tests_reviewed": "",
            "resolved_automatically": False,
            "problem_explanation_it": "",
            "manual_action_steps": ["Rimuovi i marker"],
        },
    )
    @patch("pr_merge_watcher.ocr.run_opencode_with_fallback", return_value=(True, "m/free", "ok", 4.0))
    @patch("pr_merge_watcher.ocr.select_best_models_runtime", return_value=(["m/free"], "reason"))
    @patch("pr_merge_watcher.collect_pr_diagnostic_context", return_value=("diag", ["main.py"]))
    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_attempt_opencode_problem_fix_checks_working_tree_markers_and_rolls_back(
        self, mock_cmd, _diag, _select, _run, _parse, _cleanup, mock_markers, _modified, mock_rollback
    ):
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]
        res = pmw.attempt_opencode_problem_fix(_pr(71), "check CI falliti: test", {}, "opencode", ["m/free"])
        self.assertFalse(res["fixed"])
        self.assertFalse(res["merged"])
        self.assertIn("Marker di conflitto", res["explanation"])
        mock_markers.assert_called_once_with(["main.py", "nuovo.py"])
        mock_rollback.assert_called_once()
        self.assertEqual(res["manual_steps"], ["Rimuovi i marker"])

    @patch("pr_merge_watcher.ocr.merge_pull_request", return_value=(False, "branch protetto"))
    @patch("pr_merge_watcher.ocr.record_model_outcome")
    @patch("pr_merge_watcher.ocr.verify_and_self_heal_tests", return_value=(True, "nessuna modifica", [], False))
    @patch("pr_merge_watcher.ocr.get_modified_code_files", return_value=[])
    @patch("pr_merge_watcher.pcr.find_remaining_conflict_markers", return_value=[])
    @patch("pr_merge_watcher.ocr._cleanup_report_file")
    @patch(
        "pr_merge_watcher.parse_problem_resolution_report",
        return_value={
            "summary_it": "",
            "applied_fixes": [],
            "tests_reviewed": "",
            "resolved_automatically": False,
            "problem_explanation_it": "Serve una review umana",
            "manual_action_steps": [],
        },
    )
    @patch("pr_merge_watcher.ocr.run_opencode_with_fallback", return_value=(True, "m/free", "ok", 4.0))
    @patch("pr_merge_watcher.ocr.select_best_models_runtime", return_value=(["m/free"], "reason"))
    @patch("pr_merge_watcher.collect_pr_diagnostic_context", return_value=("diag", ["main.py"]))
    @patch("pr_merge_watcher.ocr._run_cmd")
    def test_attempt_opencode_problem_fix_reports_manual_steps_when_merge_still_blocked(
        self, mock_cmd, _diag, _select, _run, _parse, _cleanup, _markers, _modified, _verify, _record, _merge
    ):
        mock_cmd.side_effect = [
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]
        res = pmw.attempt_opencode_problem_fix(_pr(72), "stato merge=BLOCKED", {}, "opencode", ["m/free"])
        self.assertFalse(res["fixed"])
        self.assertFalse(res["merged"])
        self.assertEqual(res["explanation"], "Serve una review umana")
        self.assertTrue(res["manual_steps"])

    @patch("pr_merge_watcher.ocr._run_cmd", return_value=MagicMock(returncode=1, stdout="", stderr="boom"))
    def test_attempt_opencode_problem_fix_handles_fetch_failure(self, _cmd):
        res = pmw.attempt_opencode_problem_fix(_pr(73), "test", {}, "opencode", [])
        self.assertFalse(res["fixed"])
        self.assertFalse(res["merged"])
        self.assertIn("git fetch fallito", res["explanation"])
        self.assertTrue(res["manual_steps"])

    @patch("pr_merge_watcher.ocr.tg_send")
    @patch("pr_merge_watcher.list_pending_prs", return_value=[])
    @patch("pr_merge_watcher.load_json_safe", return_value={})
    def test_main_notifies_when_empty_and_flag_enabled(self, _load, _list, mock_tg):
        with patch.object(pmw, "NOTIFY_IF_EMPTY", True):
            pmw.main()
        mock_tg.assert_called_once()
        self.assertIn("nessuna Pull Request", mock_tg.call_args.args[0])

    @patch("pr_merge_watcher.ocr.tg_send")
    @patch("pr_merge_watcher.list_pending_prs", return_value=[])
    @patch("pr_merge_watcher.load_json_safe", return_value={})
    def test_main_stays_silent_when_empty_and_flag_disabled(self, _load, _list, mock_tg):
        with patch.object(pmw, "NOTIFY_IF_EMPTY", False):
            pmw.main()
        mock_tg.assert_not_called()

    @patch("pr_merge_watcher.atomic_write_json")
    @patch("pr_merge_watcher.ocr.tg_send")
    @patch("pr_merge_watcher.process_single_pr")
    @patch("pr_merge_watcher.ocr.discover_available_models", return_value=[])
    @patch("pr_merge_watcher.ocr.resolve_opencode_bin", return_value="opencode")
    @patch("pr_merge_watcher.ocr._run_cmd")
    @patch("pr_merge_watcher.list_pending_prs", return_value=[_pr(80)])
    @patch("pr_merge_watcher.load_json_safe", return_value={})
    def test_main_writes_state_and_sends_telegram_report(
        self, _load, _list, _cmd, _bin, _models, mock_process, mock_tg, mock_write
    ):
        mock_process.return_value = {
            "pr_number": "80",
            "url": "",
            "action": "merged",
            "merged": True,
            "model": "",
            "detail": "PR mergiata",
            "manual_steps": [],
        }
        pmw.main()
        mock_process.assert_called_once()
        mock_write.assert_called_once()
        state_path, state = mock_write.call_args.args
        self.assertEqual(state_path, pmw.ocr.STATE_FILE)
        self.assertIn("last_pr_watch_at", state)
        mock_tg.assert_called_once()
        self.assertIn("PR #80", mock_tg.call_args.args[0])

    @patch("pr_merge_watcher.atomic_write_json")
    @patch("pr_merge_watcher.ocr.tg_send")
    @patch("pr_merge_watcher.ocr.resolve_opencode_bin", return_value="opencode")
    @patch("pr_merge_watcher.ocr.discover_available_models", return_value=[])
    @patch("pr_merge_watcher.ocr._run_cmd")
    @patch("pr_merge_watcher.pcr._abort_merge_safely")
    @patch("pr_merge_watcher.process_single_pr")
    @patch("pr_merge_watcher.list_pending_prs", return_value=[_pr(90), _pr(91)])
    @patch("pr_merge_watcher.load_json_safe", return_value={})
    def test_main_isolates_per_pr_exceptions(
        self, _load, _list, mock_process, mock_abort, _cmd, _bin, _models, mock_tg, mock_write
    ):
        mock_process.side_effect = [
            RuntimeError("boom imprevisto"),
            {
                "pr_number": "91",
                "url": "",
                "action": "merged",
                "merged": True,
                "model": "",
                "detail": "PR mergiata",
                "manual_steps": [],
            },
        ]
        pmw.main()
        self.assertEqual(mock_process.call_count, 2)
        mock_abort.assert_called_once()
        mock_write.assert_called_once()
        msg = mock_tg.call_args.args[0]
        self.assertIn("PR #90", msg)
        self.assertIn("Eccezione imprevista", msg)
        self.assertIn("PR #91", msg)


if __name__ == "__main__":
    unittest.main()
