import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import drive_social_audit as dsa
from scripts import workflow_handoff as whf


class TestWorkflowHandoffAllFlows(unittest.TestCase):
    def test_budget_guard_checkpoint_and_extra_outputs(self):
        with whf.BudgetGuard(soft_budget_s=0.01, hard_budget_s=0.0) as guard:
            guard.start_ts -= 1.0
            with self.assertRaises(whf.TimeBudgetExceeded) as ctx:
                guard.check("billing")
        self.assertEqual(ctx.exception.phase, "billing")

        with tempfile.TemporaryDirectory() as tmp:
            cp_file = Path(tmp) / "cp.json"
            out_file = Path(tmp) / "gh_out.txt"
            whf.save_checkpoint(cp_file, {"digest_sent": True})
            self.assertTrue(whf.load_checkpoint(cp_file, max_age_s=3600)["digest_sent"])
            whf.clear_checkpoint(cp_file)
            self.assertFalse(cp_file.exists())

            whf.write_github_handoff_outputs(
                needs_continue=True,
                next_hop=2,
                phase="video:v1",
                extra_outputs={"remaining_proposals": 5},
                output_path=str(out_file),
            )
            txt = out_file.read_text(encoding="utf-8")
            self.assertIn("needs_continue=true\n", txt)
            self.assertIn("next_hop=2\n", txt)
            self.assertIn("remaining_proposals=5\n", txt)

    def test_all_four_long_workflows_have_handoff_and_actions_write(self):
        specs = [
            ("gmail_digest_cron.yml", "run_digest", "gmail_digest_cron.yml/dispatches"),
            ("yt_catalog_audit.yml", "run_yt_audit", "yt_catalog_audit.yml/dispatches"),
            ("drive_social_audit.yml", "run_drive_audit", "drive_social_audit.yml/dispatches"),
            ("social_audit.yml", "run_social_audit", "social_audit.yml/dispatches"),
        ]
        wf_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        for fname, step_id, dispatch_sub in specs:
            with self.subTest(workflow=fname):
                txt = (wf_dir / fname).read_text(encoding="utf-8")
                self.assertIn("actions: write", txt)
                self.assertIn("continuation_hop:", txt)
                self.assertIn(f"id: {step_id}", txt)
                self.assertIn(f"steps.{step_id}.outputs.needs_continue == 'true'", txt)
                self.assertIn(dispatch_sub, txt)
                self.assertIn("if: always()", txt)

    def test_drive_social_audit_pauses_and_resumes_without_rescanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp_f = str(Path(tmp) / "drive_cp.json")
            prop_f = str(Path(tmp) / "drive_props.json")
            hist_f = str(Path(tmp) / "drive_hist.json")
            gh_out = str(Path(tmp) / "gh_out.txt")

            folders = [{"Name": "Track_A", "ModTime": "2026-12-08T10:00:00Z"}, {"Name": "Track_B", "ModTime": "2026-12-07T10:00:00Z"}]
            cand_a = {"id": "drv_a", "dedup_key": "k_a", "title": "Track A", "artist": "ItPhonk", "channel": "itphonk", "root": "Suno_Viral_Agent", "folder": "Track_A", "video_name": "short_18s.mp4"}
            cand_b = {"id": "drv_b", "dedup_key": "k_b", "title": "Track B", "artist": "ItPhonk", "channel": "itphonk", "root": "Suno_Viral_Agent", "folder": "Track_B", "video_name": "short_18s.mp4"}

            def fake_lsjson(remote_path, dirs_only=False, files_only=False):
                return list(folders) if dirs_only else [{"Name": "short_18s.mp4", "ID": "file_1"}]

            def fake_extract(root, dname, files, read_text_fn=None):
                return [cand_a] if dname == "Track_A" else [cand_b]

            def pause_on_track_b(self_guard, phase):
                if "Track_B" in phase:
                    raise whf.TimeBudgetExceeded(phase, 541.0, hard=False)

            slots = {"social_at": "2026-12-10T18:00:00Z", "social_label": "Gio 18:00", "yt_at": "2026-12-10T19:00:00Z", "yt_label": "Gio 19:00"}

            env0 = {"CONTINUATION_HOP": "0", "MAX_CONTINUATION_HOPS": "4", "DRIVE_AUDIT_SOFT_BUDGET_S": "540", "DRIVE_AUDIT_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env0, clear=False), \
                 patch.object(dsa, "CHECKPOINT_FILE", cp_f), \
                 patch.object(dsa, "PROPOSALS_FILE", prop_f), \
                 patch.object(dsa, "HISTORY_FILE", hist_f), \
                 patch.object(dsa, "get_drive_roots", return_value=["Suno_Viral_Agent"]), \
                 patch.object(dsa, "_detect_available_buffer_services", return_value={"itphonk": {"tiktok"}}), \
                 patch.object(dsa, "_detect_yt_channels_ready", return_value=set()), \
                 patch.object(dsa, "_rclone_lsjson", side_effect=fake_lsjson), \
                 patch.object(dsa, "extract_candidates_from_folder", side_effect=fake_extract), \
                 patch.object(dsa, "check_platform_availability", return_value=["tiktok"]), \
                 patch.object(dsa, "_compute_social_slots", return_value=slots), \
                 patch.object(dsa, "_send_telegram"), \
                 patch.object(whf.BudgetGuard, "check", pause_on_track_b):
                props0 = dsa.run_audit(max_proposals=4)

            self.assertEqual([p["id"] for p in props0], ["drv_a"])
            self.assertTrue(Path(cp_f).is_file())
            self.assertIn("needs_continue=true", Path(gh_out).read_text(encoding="utf-8"))

            Path(gh_out).write_text("", encoding="utf-8")
            seen_extracts = []

            def fake_extract_hop1(root, dname, files, read_text_fn=None):
                seen_extracts.append(dname)
                return [cand_a] if dname == "Track_A" else [cand_b]

            env1 = {"CONTINUATION_HOP": "1", "MAX_CONTINUATION_HOPS": "4", "DRIVE_AUDIT_SOFT_BUDGET_S": "540", "DRIVE_AUDIT_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env1, clear=False), \
                 patch.object(dsa, "CHECKPOINT_FILE", cp_f), \
                 patch.object(dsa, "PROPOSALS_FILE", prop_f), \
                 patch.object(dsa, "HISTORY_FILE", hist_f), \
                 patch.object(dsa, "get_drive_roots", return_value=["Suno_Viral_Agent"]), \
                 patch.object(dsa, "_detect_available_buffer_services", return_value={"itphonk": {"tiktok"}}), \
                 patch.object(dsa, "_detect_yt_channels_ready", return_value=set()), \
                 patch.object(dsa, "_rclone_lsjson", side_effect=fake_lsjson), \
                 patch.object(dsa, "extract_candidates_from_folder", side_effect=fake_extract_hop1), \
                 patch.object(dsa, "check_platform_availability", return_value=["tiktok"]), \
                 patch.object(dsa, "_compute_social_slots", return_value=slots), \
                 patch.object(dsa, "_send_telegram"):
                props1 = dsa.run_audit(max_proposals=3)

            self.assertEqual(seen_extracts, ["Track_B"])
            self.assertEqual([p["id"] for p in props1], ["drv_b"])
            self.assertFalse(Path(cp_f).exists())
            self.assertIn("needs_continue=false", Path(gh_out).read_text(encoding="utf-8"))

    def test_gmail_digest_pauses_and_resumes_without_duplicate_digest(self):
        try:
            import gmail_digest as gd
        except ImportError:
            self.skipTest("google-genai/googleapiclient non installati in questo ambiente")

        with tempfile.TemporaryDirectory() as tmp:
            cp_file = str(Path(tmp) / "gmail_cp.json")
            gh_out = str(Path(tmp) / "gh_out.txt")
            accounts = [("imerio91@gmail.com", "tok1"), ("spimaiproject@gmail.com", "tok2")]
            sample_email = [{
                "account": "imerio91@gmail.com", "message_id": "m1", "from": "Test <a@b.com>",
                "sender_name": "Test", "sender_email": "a@b.com", "subject": "Hello",
                "snippet": "Body", "body": "Body", "attachments": [], "unsubscribe_info": {},
            }]

            def _pause_on_billing(self_guard, phase):
                if phase == "billing":
                    raise whf.TimeBudgetExceeded("billing", 421.0, hard=False)

            env0 = {"CONTINUATION_HOP": "0", "MAX_CONTINUATION_HOPS": "4", "GMAIL_DIGEST_SOFT_BUDGET_S": "420", "GMAIL_DIGEST_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env0, clear=False), \
                 patch.object(gd, "ACCOUNTS", accounts), \
                 patch.object(gd, "CHECKPOINT_FILE", cp_file), \
                 patch.object(gd, "SUBSCRIPTIONS_FILE", str(Path(tmp) / "subs.json")), \
                 patch.object(gd, "PENDING_UNSUBS_FILE", str(Path(tmp) / "unsubs.json")), \
                 patch.object(gd, "CURATORS_HISTORY_FILE", str(Path(tmp) / "cur.json")), \
                 patch.object(gd, "PENDING_EMAILS_FILE", str(Path(tmp) / "pmail.json")), \
                 patch.object(gd, "DISTROKID_PROCESSED_FILE", str(Path(tmp) / "dk.json")), \
                 patch.object(whf.BudgetGuard, "check", _pause_on_billing), \
                 patch("gmail_digest.fetch_unread_last_24h", side_effect=[sample_email, []]) as m_fetch, \
                 patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False)), \
                 patch("gmail_digest.run_subprompt_1_digest", return_value={"digest_html": "<b>Digest</b>", "billing_items": [], "recommended_unsubscribes": []}) as m_p1, \
                 patch("gmail_digest.send_telegram_html"), \
                 patch("gmail_digest.send_mark_read_buttons"):
                gd._run_main()

            self.assertEqual(m_fetch.call_count, 2)
            self.assertEqual(m_p1.call_count, 1)
            self.assertIn("needs_continue=true", Path(gh_out).read_text(encoding="utf-8"))

            Path(gh_out).write_text("", encoding="utf-8")
            env1 = {"CONTINUATION_HOP": "1", "MAX_CONTINUATION_HOPS": "4", "GMAIL_DIGEST_SOFT_BUDGET_S": "420", "GMAIL_DIGEST_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env1, clear=False), \
                 patch.object(gd, "ACCOUNTS", accounts), \
                 patch.object(gd, "CHECKPOINT_FILE", cp_file), \
                 patch.object(gd, "SUBSCRIPTIONS_FILE", str(Path(tmp) / "subs.json")), \
                 patch.object(gd, "PENDING_UNSUBS_FILE", str(Path(tmp) / "unsubs.json")), \
                 patch.object(gd, "CURATORS_HISTORY_FILE", str(Path(tmp) / "cur.json")), \
                 patch.object(gd, "PENDING_EMAILS_FILE", str(Path(tmp) / "pmail.json")), \
                 patch.object(gd, "DISTROKID_PROCESSED_FILE", str(Path(tmp) / "dk.json")), \
                 patch("gmail_digest.fetch_unread_last_24h") as m_fetch2, \
                 patch("gmail_digest.auto_mark_old_unread_as_read") as m_auto2, \
                 patch("gmail_digest.run_subprompt_1_digest") as m_p1_2, \
                 patch("gmail_digest.fetch_recent_distrokid_emails", return_value=[]), \
                 patch("gmail_digest.curator_crm.process_curator_replies", return_value=False), \
                 patch("gmail_digest.curator_crm.propose_7day_followups", return_value=False), \
                 patch("gmail_digest.send_telegram_html"):
                gd._run_main()

            m_fetch2.assert_not_called()
            m_auto2.assert_not_called()
            m_p1_2.assert_not_called()
            self.assertFalse(Path(cp_file).exists())
            self.assertIn("needs_continue=false", Path(gh_out).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
