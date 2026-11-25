import base64
import json
import os
import tempfile
import unittest
from email import message_from_bytes
from unittest.mock import MagicMock, patch

os.environ.setdefault("MAIL_ID", "m_test_1")
os.environ.setdefault("GMAIL_CLIENT_ID", "test-cid")
os.environ.setdefault("GMAIL_CLIENT_SECRET", "test-csec")
os.environ.setdefault("TELEGRAM_TOKEN", "test-tg")
os.environ.setdefault("TELEGRAM_CHAT_ID", "12345")

import send_curator_email as sce


class TestSendCuratorEmail(unittest.TestCase):
    @patch("send_curator_email.notify_telegram")
    @patch("send_curator_email.get_gmail_service")
    def test_sends_from_artist_account_with_promocard_attachment(self, mock_get_svc, mock_tg):
        # Mock servizio sorgente (imerio91) che restituisce i byte della Promo Card
        src_svc = MagicMock()
        fake_jpg = base64.urlsafe_b64encode(b"\xff\xd8\xff\xe0FAKEJPEG").decode("utf-8")
        src_svc.users().messages().attachments().get().execute.return_value = {"data": fake_jpg}

        # Mock servizio mittente (itphonk0) che invia l'email
        sender_svc = MagicMock()
        sender_svc.users().messages().send().execute.return_value = {"id": "sent_999"}

        def svc_router(account):
            return src_svc if account == "imerio91@gmail.com" else sender_svc

        mock_get_svc.side_effect = svc_router

        with tempfile.TemporaryDirectory() as tmp:
            pend_path = os.path.join(tmp, "pending_emails.json")
            with open(pend_path, "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "id": "m_test_1",
                        "status": "approved",
                        "sender_account": "itphonk0@gmail.com",
                        "source_account": "imerio91@gmail.com",
                        "artist": "ItPhonk",
                        "title": "Tiki Taka",
                        "curator_name": "Test Curator",
                        "to_email": "curator@example.com",
                        "subject": 'Playlist Submission for "PHONK": ItPhonk - "Tiki Taka"',
                        "body": "Hello curator!",
                        "promo_card": {
                            "account": "imerio91@gmail.com",
                            "message_id": "msg_card",
                            "attachment_id": "att_card",
                            "filename": "promocard.jpg",
                        },
                    }
                ], f)

            with patch.object(sce, "PENDING_FILE", pend_path), \
                 patch.object(sce, "MAIL_ID", "m_test_1"):
                sce.main()

            # Verifica MIME inviato
            send_call = sender_svc.users().messages().send.call_args
            raw_b64 = send_call.kwargs["body"]["raw"]
            mime_msg = message_from_bytes(base64.urlsafe_b64decode(raw_b64))
            self.assertEqual(mime_msg["From"], "itphonk0@gmail.com")
            self.assertEqual(mime_msg["To"], "curator@example.com")
            self.assertTrue(mime_msg.is_multipart())
            filenames = [p.get_filename() for p in mime_msg.walk() if p.get_filename()]
            self.assertIn("promocard.jpg", filenames)

            # Verifica stato aggiornato a "sent" e notifica Telegram
            with open(pend_path, "r", encoding="utf-8") as f:
                updated = json.load(f)
            self.assertEqual(updated[0]["status"], "sent")
            mock_tg.assert_called_once()

    @patch("send_curator_email.notify_telegram")
    @patch("send_curator_email.get_gmail_service")
    def test_refuses_to_send_when_not_approved(self, mock_get_svc, mock_tg):
        for status in ("pending", "discarded"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                pend_path = os.path.join(tmp, "pending_emails.json")
                with open(pend_path, "w", encoding="utf-8") as f:
                    json.dump([{"id": "m_test_2", "status": status, "sender_account": "itphonk0@gmail.com",
                                "to_email": "curator@example.com", "subject": "s", "body": "b"}], f)
                with patch.object(sce, "PENDING_FILE", pend_path), patch.object(sce, "MAIL_ID", "m_test_2"):
                    with self.assertRaises(ValueError):
                        sce.main()
                mock_get_svc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
