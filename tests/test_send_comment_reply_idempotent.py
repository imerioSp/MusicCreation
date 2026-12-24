"""Test di idempotenza dell'invio risposte commenti (send_comment_reply.main)."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import send_comment_reply as scr


class TestSendCommentReplyIdempotent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_file = Path(tmp.name) / "pending_comment_replies.json"
        self.state_file.write_text(json.dumps([{
            "id": "r1",
            "status": "approved",
            "platform": "youtube",
            "channel": "channel_a",
            "raw_comment_id": "c1",
            "reply_text": "Grazie!",
            "author": "Luca",
        }]), encoding="utf-8")
        for target, value in (
            ("PENDING_REPLIES_FILE", str(self.state_file)),
            ("REPLY_ID", "r1"),
        ):
            p = patch.object(scr, target, value)
            p.start()
            self.addCleanup(p.stop)
        self.telegram = patch.object(scr, "send_telegram_resilient").start()
        self.addCleanup(patch.stopall)
        self.items = self._items

    def _items(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def test_main_sends_once_and_marks_sent(self):
        with patch.object(scr, "send_reply_to_platform", return_value="YouTube") as send:
            scr.main()
        send.assert_called_once()
        item = self.items()[0]
        self.assertEqual(item["status"], "sent")
        self.assertEqual(item["send_state"], "sent")
        self.assertIn("sent_at", item)
        self.telegram.assert_called_once()

    def test_main_second_run_does_not_resend(self):
        with patch.object(scr, "send_reply_to_platform", return_value="YouTube") as send:
            scr.main()
            scr.main()
        send.assert_called_once()

    def test_failure_marks_error_and_allows_retry(self):
        with patch.object(scr, "send_reply_to_platform", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                scr.main()
        item = self.items()[0]
        self.assertEqual(item["status"], "approved")
        self.assertEqual(item["send_state"], "error")
        self.assertIn("boom", item["send_error"])

        with patch.object(scr, "send_reply_to_platform", return_value="YouTube") as send:
            scr.main()
        send.assert_called_once()
        self.assertEqual(self.items()[0]["status"], "sent")

    def test_fresh_sending_claim_blocks_a_second_run(self):
        items = self.items()
        items[0].update({
            "send_state": "sending",
            "send_request_id": "other-run",
            "send_requested_at": datetime.now(timezone.utc).isoformat(),
        })
        self.state_file.write_text(json.dumps(items), encoding="utf-8")
        with patch.object(scr, "send_reply_to_platform") as send:
            with self.assertRaises(RuntimeError):
                scr.main()
        send.assert_not_called()

    def test_stale_sending_claim_is_marked_unknown_and_not_resent(self):
        items = self.items()
        items[0].update({
            "send_state": "sending",
            "send_request_id": "dead-run",
            "send_requested_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        })
        self.state_file.write_text(json.dumps(items), encoding="utf-8")
        with patch.object(scr, "send_reply_to_platform") as send:
            with self.assertRaises(scr.SendStateUncertain):
                scr.main()
        send.assert_not_called()
        item = self.items()[0]
        self.assertEqual(item["send_state"], "unknown_sent")
        self.assertEqual(item["status"], "approved")

    def test_unknown_sent_blocks_resend(self):
        items = self.items()
        items[0]["send_state"] = "unknown_sent"
        self.state_file.write_text(json.dumps(items), encoding="utf-8")
        with patch.object(scr, "send_reply_to_platform") as send:
            with self.assertRaises(scr.SendStateUncertain):
                scr.main()
        send.assert_not_called()

    def test_crash_after_send_before_save_is_not_resent(self):
        sent = []

        def _send_then_crash(_rec):
            sent.append("sent")
            raise SystemExit(1)  # simula il processo morto: non passa da except Exception

        with patch.object(scr, "send_reply_to_platform", side_effect=_send_then_crash):
            with self.assertRaises(SystemExit):
                scr.main()

        # Il claim "sending" resta su disco, come dopo un crash prima del salvataggio.
        item = self.items()[0]
        self.assertEqual(item["send_state"], "sending")
        self.assertEqual(item["status"], "approved")

        # Al run successivo, dopo il TTL, il claim scaduto non deve produrre un secondo invio.
        item["send_requested_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.state_file.write_text(json.dumps([item]), encoding="utf-8")
        with patch.object(scr, "send_reply_to_platform") as send:
            with self.assertRaises(scr.SendStateUncertain):
                scr.main()
        send.assert_not_called()
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.items()[0]["send_state"], "unknown_sent")

    def test_missing_raw_comment_id_raises_clear_error(self):
        with patch.object(scr.yac, "get_youtube_service") as get_yt:
            with self.assertRaises(ValueError) as ctx:
                scr.send_reply_to_platform({"id": "r1", "platform": "youtube", "reply_text": "Ciao"})
        self.assertIn("raw_comment_id", str(ctx.exception))
        get_yt.assert_not_called()

    def test_unapproved_reply_is_not_sent(self):
        items = self.items()
        items[0]["status"] = "pending"
        self.state_file.write_text(json.dumps(items), encoding="utf-8")
        with patch.object(scr, "send_reply_to_platform") as send:
            with self.assertRaises(ValueError):
                scr.main()
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
