import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"
os.environ["OPENCODE_LLM_ROUTER"] = "0"
os.environ["FREE_AI_ROUTER_ENABLED"] = "0"

import gmail_digest as gd


class TestGmailDigestResilience(unittest.TestCase):
    @patch("gmail_digest.time.sleep")
    @patch("gmail_digest.requests.post")
    def test_post_telegram_resilient_retries_on_connection_reset_error(self, mock_post, _sleep):
        mock_ok = MagicMock(status_code=200)
        mock_ok.raise_for_status.return_value = None
        mock_ok.json.return_value = {"ok": True}

        mock_post.side_effect = [
            ConnectionResetError(104, "Connection reset by peer"),
            mock_ok,
        ]
        with patch.dict(os.environ, {"TELEGRAM_TOKEN": "123:ABC"}):
            res = gd._post_telegram_resilient("sendMessage", {"chat_id": "1", "text": "Digest ok"}, retries=3)
        self.assertTrue(res.get("ok"))
        self.assertEqual(mock_post.call_count, 2)

    @patch("gmail_digest.save_json")
    @patch("gmail_digest.load_json", return_value=[])
    @patch("gmail_digest.send_telegram_html")
    @patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False))
    def test_run_main_all_missing_tokens_exits_nonzero(
        self, _am, mock_send, _load, _save
    ):
        # All tokens empty in ACCOUNTS
        with patch.object(gd, "ACCOUNTS", [
            ("a@example.org", ""),
            ("b@example.org", ""),
            ("c@example.org", ""),
            ("d@example.org", ""),
        ]):
            with self.assertRaises(SystemExit) as ctx:
                gd._run_main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertTrue(mock_send.called)
        sent_text = mock_send.call_args[0][0]
        self.assertIn("impossibile verificare", sent_text.lower())

    @patch("gmail_digest.fetch_recent_distrokid_emails", return_value=[])
    @patch("gmail_digest.send_mark_read_buttons")
    @patch("gmail_digest.save_json")
    @patch("gmail_digest.load_json", return_value=[])
    @patch("gmail_digest.send_telegram_html")
    @patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False))
    @patch("gmail_digest.fetch_unread_last_24h")
    def test_run_main_one_error_reports_unverified(
        self, mock_fetch, _am, mock_send, _load, _save, _markbtn, _dk
    ):
        def fetch_side(acc, tok):
            if acc == "a@example.org":
                raise RuntimeError("boom api")
            return []
        mock_fetch.side_effect = fetch_side
        with patch.object(gd, "ACCOUNTS", [
            ("a@example.org", "t1"),
            ("b@example.org", "t2"),
            ("c@example.org", "t3"),
            ("d@example.org", "t4"),
        ]):
            try:
                gd._run_main()
            except SystemExit:
                self.fail("_run_main raised SystemExit unexpectedly")
        joined = " ".join(str(c[0][0]) for c in mock_send.call_args_list)
        self.assertRegex(joined, r"(?i)non verificate")

    @patch("gmail_digest.fetch_recent_distrokid_emails", return_value=[])
    @patch("gmail_digest.send_mark_read_buttons")
    @patch("gmail_digest.save_json")
    @patch("gmail_digest.load_json", return_value=[])
    @patch("gmail_digest.send_telegram_html")
    @patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False))
    @patch("gmail_digest.fetch_unread_last_24h")
    def test_run_main_partial_missing_token_reports_unverified(
        self, mock_fetch, _am, mock_send, _load, _save, _markbtn, _dk
    ):
        mock_fetch.return_value = []
        with patch.object(gd, "ACCOUNTS", [
            ("a@example.org", "t1"),
            ("b@example.org", ""),  # missing
            ("c@example.org", "t3"),
            ("d@example.org", "t4"),
        ]):
            try:
                gd._run_main()
            except SystemExit:
                self.fail("_run_main raised SystemExit unexpectedly")
        joined = " ".join(str(c[0][0]) for c in mock_send.call_args_list)
        self.assertRegex(joined, r"(?i)non verificate|token mancante")

    @patch("gmail_digest.fetch_recent_distrokid_emails", return_value=[])
    @patch("gmail_digest.run_subprompt_1_digest", return_value={"digest_html": "ok", "billing_items": [], "recommended_unsubscribes": []})
    @patch("gmail_digest.send_mark_read_buttons")
    @patch("gmail_digest.save_json")
    @patch("gmail_digest.load_json", return_value=[])
    @patch("gmail_digest.send_telegram_html")
    @patch("gmail_digest.auto_mark_old_unread_as_read", return_value=(0, False))
    @patch("gmail_digest.fetch_unread_last_24h")
    def test_run_main_mix_emails_and_unverified_account(
        self, mock_fetch, _am, mock_send, _load, _save, _markbtn, _p1, _dk
    ):
        def fetch_side(acc, tok):
            if acc == "a@example.org":
                return [{"account": acc, "message_id": "m1", "from": "x", "subject": "s", "body": "", "snippet": ""}]
            if acc == "b@example.org":
                raise RuntimeError("net err")
            return []
        mock_fetch.side_effect = fetch_side
        with patch.object(gd, "ACCOUNTS", [
            ("a@example.org", "t1"),
            ("b@example.org", "t2"),
            ("c@example.org", "t3"),
            ("d@example.org", "t4"),
        ]):
            try:
                gd._run_main()
            except SystemExit:
                self.fail("_run_main raised SystemExit unexpectedly")
        joined = " ".join(str(c[0][0]) for c in mock_send.call_args_list)
        self.assertRegex(joined, r"(?i)non verificate")


if __name__ == "__main__":
    unittest.main()
