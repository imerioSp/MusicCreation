import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

from scripts import workflow_handoff as whf


class TestWorkflowHandoffAndContinuation(unittest.TestCase):
    def test_budget_guard_triggers_time_budget_exceeded_when_elapsed(self):
        with whf.BudgetGuard(soft_budget_s=0.01, hard_budget_s=0.0) as guard:
            guard.start_ts -= 1.0
            with self.assertRaises(whf.TimeBudgetExceeded) as ctx:
                guard.check("billing")
        self.assertEqual(ctx.exception.phase, "billing")
        self.assertFalse(ctx.exception.hard)

    def test_checkpoint_save_load_expiry_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp_file = Path(tmp) / "cp.json"
            self.assertEqual(whf.load_checkpoint(cp_file), {})

            whf.save_checkpoint(cp_file, {"digest_sent": True, "fetched_accounts": ["a@example.org"]})
            loaded = whf.load_checkpoint(cp_file, max_age_s=3600)
            self.assertTrue(loaded["in_progress"])
            self.assertTrue(loaded["digest_sent"])
            self.assertEqual(loaded["fetched_accounts"], ["a@example.org"])

            # Scaduto -> ignorato
            loaded["updated_at"] = 1.0
            whf.atomic_write_json(cp_file, loaded)
            self.assertEqual(whf.load_checkpoint(cp_file, max_age_s=60), {})

            whf.clear_checkpoint(cp_file)
            self.assertFalse(cp_file.exists())

    def test_write_github_handoff_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "gh_out.txt"
            whf.write_github_handoff_outputs(
                needs_continue=True,
                next_hop=2,
                phase="fetch:account1@example.com",
                output_path=str(out_file),
            )
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("needs_continue=true\n", content)
            self.assertIn("next_hop=2\n", content)
            self.assertIn("paused_phase=fetch:account1@example.com\n", content)

    def test_gmail_digest_workflow_has_handoff_and_valid_concurrency(self):
        wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "gmail_digest_cron.yml"
        txt = wf.read_text(encoding="utf-8")
        self.assertIn("actions: write", txt)
        self.assertIn("continuation_hop:", txt)
        self.assertIn("concurrency:", txt)
        self.assertIn("id: run_digest", txt)
        self.assertIn("steps.run_digest.outputs.needs_continue == 'true'", txt)
        self.assertIn("gmail_digest_cron.yml/dispatches", txt)
        self.assertIn("gmail_digest_checkpoint.json", txt)

    def test_gmail_digest_pauses_saves_checkpoint_and_resumes_without_duplicate_digest(self):
        try:
            import gmail_digest as gd
        except ImportError:
            self.skipTest("google-genai/googleapiclient non installati in questo ambiente")

        with tempfile.TemporaryDirectory() as tmp:
            cp_file = str(Path(tmp) / "gmail_digest_checkpoint.json")
            gh_out = str(Path(tmp) / "github_output.txt")
            subs_f = str(Path(tmp) / "subscriptions.json")
            unsub_f = str(Path(tmp) / "pending_unsubscribes.json")
            cur_f = str(Path(tmp) / "curators_history.json")
            pmail_f = str(Path(tmp) / "pending_emails.json")
            dk_f = str(Path(tmp) / "distrokid_processed.json")

            accounts = [("account1@example.com", "tok1"), ("account3@example.com", "tok2")]
            sample_email = [{
                "account": "account1@example.com",
                "message_id": "m1",
                "from": "Test <a@b.com>",
                "sender_name": "Test",
                "sender_email": "a@b.com",
                "subject": "Hello",
                "snippet": "Body",
                "body": "Body",
                "attachments": [],
                "unsubscribe_info": {},
            }]

            # Hop 0: va in TimeBudgetExceeded subito dopo l'invio del digest (fase billing)
            def _check_pause_on_billing(self_guard, phase):
                if phase == "billing":
                    raise whf.TimeBudgetExceeded("billing", 421.0, hard=False)

            env_hop0 = {
                "CONTINUATION_HOP": "0",
                "MAX_CONTINUATION_HOPS": "4",
                "GMAIL_DIGEST_SOFT_BUDGET_S": "420",
                "GMAIL_DIGEST_HARD_BUDGET_S": "0",
                "GITHUB_OUTPUT": gh_out,
            }
            with patch.dict(os.environ, env_hop0, clear=False), \
                 patch.object(gd, "ACCOUNTS", accounts), \
                 patch.object(gd, "CHECKPOINT_FILE", cp_file), \
                 patch.object(gd, "SUBSCRIPTIONS_FILE", subs_f), \
                 patch.object(gd, "PENDING_UNSUBS_FILE", unsub_f), \
                 patch.object(gd, "CURATORS_HISTORY_FILE", cur_f), \
                 patch.object(gd, "PENDING_EMAILS_FILE", pmail_f), \
                 patch.object(gd, "DISTROKID_PROCESSED_FILE", dk_f), \
                 patch.object(whf.BudgetGuard, "check", _check_pause_on_billing), \
                 patch("gmail_digest.fetch_unread_last_24h", side_effect=[sample_email, []]) as m_fetch, \
                 patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False)), \
                 patch("gmail_digest.run_subprompt_1_digest", return_value={"digest_html": "<b>Digest</b>", "billing_items": [], "recommended_unsubscribes": []}) as m_p1, \
                 patch("gmail_digest.send_telegram_html"), \
                 patch("gmail_digest.send_mark_read_buttons"):
                gd._run_main()

            self.assertEqual(m_fetch.call_count, 2)
            self.assertEqual(m_p1.call_count, 1)
            self.assertTrue(Path(cp_file).is_file())
            out0 = Path(gh_out).read_text(encoding="utf-8")
            self.assertIn("needs_continue=true", out0)
            self.assertIn("next_hop=1", out0)

            # Hop 1: riprende dal checkpoint, NON ri-scarica le email e NON ri-invia il digest
            Path(gh_out).write_text("", encoding="utf-8")
            env_hop1 = {
                "CONTINUATION_HOP": "1",
                "MAX_CONTINUATION_HOPS": "4",
                "GMAIL_DIGEST_SOFT_BUDGET_S": "420",
                "GMAIL_DIGEST_HARD_BUDGET_S": "0",
                "GITHUB_OUTPUT": gh_out,
            }
            with patch.dict(os.environ, env_hop1, clear=False), \
                 patch.object(gd, "ACCOUNTS", accounts), \
                 patch.object(gd, "CHECKPOINT_FILE", cp_file), \
                 patch.object(gd, "SUBSCRIPTIONS_FILE", subs_f), \
                 patch.object(gd, "PENDING_UNSUBS_FILE", unsub_f), \
                 patch.object(gd, "CURATORS_HISTORY_FILE", cur_f), \
                 patch.object(gd, "PENDING_EMAILS_FILE", pmail_f), \
                 patch.object(gd, "DISTROKID_PROCESSED_FILE", dk_f), \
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
            out1 = Path(gh_out).read_text(encoding="utf-8")
            self.assertIn("needs_continue=false", out1)


if __name__ == "__main__":
    unittest.main()
