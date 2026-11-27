import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")
os.environ.setdefault("GMAIL_CLIENT_ID", "test-cid")
os.environ.setdefault("GMAIL_CLIENT_SECRET", "test-csec")
os.environ.setdefault("GITHUB_TOKEN", "ghp_test")
os.environ.setdefault("ALLOWED_USER_ID", "42")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

import gmail_digest as gd
import mark_gmail_read as mgr
from api import webhook as wh


class TestGmailMarkRead(unittest.TestCase):
    @patch("gmail_digest.get_gmail_service")
    def test_auto_mark_old_unread_calls_batch_modify(self, mock_svc_fn):
        mock_svc = MagicMock()
        mock_svc.users().messages().list().execute.return_value = {
            "messages": [{"id": "old1"}, {"id": "old2"}]
        }
        mock_svc_fn.return_value = mock_svc

        marked, perm_err = gd.auto_mark_old_unread_as_read("imerio91@gmail.com", "tok_ok", days=7)
        self.assertEqual(marked, 2)
        self.assertFalse(perm_err)
        mock_svc.users().messages().batchModify.assert_called_once_with(
            userId="me",
            body={"ids": ["old1", "old2"], "removeLabelIds": ["UNREAD"]},
        )

    @patch("gmail_digest.get_gmail_service")
    def test_auto_mark_old_unread_handles_403_gracefully(self, mock_svc_fn):
        mock_svc = MagicMock()
        mock_svc.users().messages().list().execute.return_value = {"messages": [{"id": "old1"}]}
        mock_svc.users().messages().batchModify().execute.side_effect = RuntimeError("HttpError 403 insufficient scope")
        mock_svc_fn.return_value = mock_svc

        marked, perm_err = gd.auto_mark_old_unread_as_read("imerio91@gmail.com", "tok_ro", days=7)
        self.assertEqual(marked, 0)
        self.assertTrue(perm_err)

    def test_build_mark_read_keyboard_batches_respects_64b_and_pagination(self):
        emails = [
            {
                "account": "imerio91@gmail.com",
                "message_id": f"1a2b3c4d5e6f70{i:02d}",
                "sender_name": f"Mittente Lungo {i}",
                "subject": f"Oggetto email numero {i} molto lungo per testare troncamento",
            }
            for i in range(10)
        ]
        batches = gd.build_mark_read_keyboard_batches(emails, batch_size=8)
        self.assertEqual(len(batches), 2)
        self.assertEqual(len(batches[0]), 8)
        self.assertEqual(len(batches[1]), 2)
        cb = batches[0][0][0]["callback_data"]
        self.assertTrue(cb.startswith("gm_read:i1:"))
        self.assertLessEqual(len(cb.encode("utf-8")), 64)

    @patch("mark_gmail_read.get_gmail_service")
    def test_mark_gmail_read_removes_unread_label(self, mock_svc_fn):
        mock_svc = MagicMock()
        mock_svc_fn.return_value = mock_svc
        acc = mgr.mark_message_as_read("sp", "1a2b3c4d5e6f7000")
        self.assertEqual(acc, "spimaiproject@gmail.com")
        mock_svc.users().messages().modify.assert_called_once_with(
            userId="me",
            id="1a2b3c4d5e6f7000",
            body={"removeLabelIds": ["UNREAD"]},
        )

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    def test_webhook_gm_read_dispatches_and_removes_clicked_button(self, mock_post, mock_tg):
        mock_post.return_value.status_code = 204
        client = wh.app.test_client()
        update = {
            "callback_query": {
                "id": "cb_gm_1",
                "from": {"id": 42},
                "message": {
                    "chat": {"id": 10},
                    "message_id": 88,
                    "reply_markup": {
                        "inline_keyboard": [
                            [{"text": "📖 [im91] A", "callback_data": "gm_read:i1:msgA"}],
                            [{"text": "📖 [spim] B", "callback_data": "gm_read:sp:msgB"}],
                        ]
                    },
                },
                "data": "gm_read:i1:msgA",
            }
        }
        resp = client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_called_once()
        self.assertEqual(
            mock_post.call_args.kwargs["json"]["inputs"],
            {"account_alias": "i1", "message_id": "msgA"},
        )
        edit_calls = [c for c in mock_tg.call_args_list if c.args[0] == "editMessageReplyMarkup"]
        self.assertEqual(len(edit_calls), 1)
        remaining = edit_calls[0].args[1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0][0]["callback_data"], "gm_read:sp:msgB")


if __name__ == "__main__":
    unittest.main()
