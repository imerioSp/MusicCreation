import json
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "test-tg")
os.environ.setdefault("TELEGRAM_CHAT_ID", "12345")
os.environ.setdefault("GMAIL_CLIENT_ID", "test-cid")
os.environ.setdefault("GMAIL_CLIENT_SECRET", "test-csec")
os.environ.setdefault("UNSUB_ID", "u_test_1")

import gmail_digest as gd
import unsubscribe_service as us
import optimize_gmail_prompts as ogp


class TestGmailEnhancements(unittest.TestCase):
    def test_parse_unsubscribe_headers_one_click(self):
        headers = {
            "list-unsubscribe": "<https://example.com/unsub?id=1>, <mailto:unsub@example.com>",
            "list-unsubscribe-post": "List-Unsubscribe=One-Click",
        }
        info = gd.parse_unsubscribe_headers(headers)
        self.assertTrue(info["one_click"])
        self.assertEqual(info["unsubscribe_url"], "https://example.com/unsub?id=1")
        self.assertEqual(info["unsubscribe_mailto"], "mailto:unsub@example.com")

    def test_collect_unsubscribe_candidates_skips_kept_senders(self):
        emails = [
            {
                "account": "imerio91@gmail.com",
                "sender_email": "promo@shop.com",
                "sender_name": "Shop",
                "subject": "Sconti -50%",
                "unsubscribe_info": {"unsubscribe_url": "https://shop.com/u", "unsubscribe_mailto": "", "one_click": True},
            },
            {
                "account": "imerio91@gmail.com",
                "sender_email": "keep@news.com",
                "sender_name": "KeepMe",
                "subject": "Weekly",
                "unsubscribe_info": {"unsubscribe_url": "https://news.com/u", "unsubscribe_mailto": "", "one_click": True},
            },
        ]
        pending_unsubs = [{"account": "imerio91@gmail.com", "sender_email": "keep@news.com", "status": "kept"}]
        cands = gd.collect_unsubscribe_candidates(emails, pending_unsubs)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["sender_email"], "promo@shop.com")

    def test_split_telegram_chunks_respects_newlines(self):
        text = "<b>Riga 1</b>\n" * 400
        chunks = gd.split_telegram_chunks(text, max_len=100)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        self.assertTrue(all(c.endswith("\n") for c in chunks))

    @patch("unsubscribe_service.notify_telegram")
    @patch("unsubscribe_service.requests.post")
    def test_unsubscribe_one_click_post(self, mock_post, mock_tg):
        mock_post.return_value.status_code = 200
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "pending_unsubscribes.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump([{
                    "id": "u_test_1",
                    "status": "approved",
                    "account": "imerio91@gmail.com",
                    "sender_name": "Shop Promo",
                    "sender_email": "promo@shop.com",
                    "unsubscribe_url": "https://shop.com/unsub",
                    "unsubscribe_mailto": "",
                    "one_click": True,
                }], f)
            with patch.object(us, "PENDING_UNSUBS_FILE", p), patch.object(us, "UNSUB_ID", "u_test_1"):
                us.main()
            with open(p, "r", encoding="utf-8") as f:
                updated = json.load(f)
            self.assertEqual(updated[0]["status"], "unsubscribed")
            mock_tg.assert_called_once()

    def test_gmail_prompts_json_integrity(self):
        data = ogp.load_json("gmail_prompts.json", {})
        self.assertIn("digest_guidelines", data)
        self.assertIn("itphonk", data.get("curator_guidelines", {}))
        self.assertIn("spim", data.get("curator_guidelines", {}))
        self.assertIn("unsubscribe_guidelines", data)


    def test_build_gmail_url_and_sanitize_html(self):
        url = gd.build_gmail_url("imerio91@gmail.com", "abc123")
        self.assertEqual(url, "https://mail.google.com/mail/?authuser=imerio91%40gmail.com#all/abc123")
        cleaned = gd.sanitize_telegram_html('<p><b>Test</b><br><a href="https://example.com">Link</a></p>')
        self.assertIn('<b>Test</b>', cleaned)
        self.assertIn('<a href="https://example.com">Link</a>', cleaned)
        self.assertNotIn("<p>", cleaned)
        self.assertNotIn("<br>", cleaned)


    @patch("gmail_digest.extract_billing_from_pdf")
    @patch("gmail_digest.get_gmail_service")
    def test_enrich_billing_items_from_pdf(self, mock_get_svc, mock_extract):
        import base64 as _b64
        from unittest.mock import MagicMock

        mock_svc = MagicMock()
        mock_svc.users().messages().attachments().get().execute.return_value = {
            "data": _b64.urlsafe_b64encode(b"%PDF-1.4 FAKE BILL").decode("utf-8")
        }
        mock_get_svc.return_value = mock_svc
        mock_extract.return_value = gd.PdfBillingExtract(
            amount_eur=39.90,
            next_renewal_date="2026-12-09",
            billing_period="Novembre 2026",
            customer_code="TIM-9988",
            notes="Addebito SDD",
        )

        billing = [{
            "account": "imerio91@gmail.com",
            "service": "TIM Linea Fissa",
            "amount_eur": 0.0,
            "frequency": "monthly",
            "next_renewal_date": "",
            "is_recurring": True,
            "notes": "",
        }]
        emails = [{
            "account": "imerio91@gmail.com",
            "message_id": "msg_tim_1",
            "from": "TIM <fatture@tim.it>",
            "subject": "La tua fattura TIM di Novembre",
            "attachments": [{"filename": "fattura_tim_nov.pdf", "attachment_id": "att_pdf_1", "mime_type": "application/pdf"}],
        }]

        with patch.object(gd, "ACCOUNTS", [("imerio91@gmail.com", "fake_refresh_tok")]):
            count = gd.enrich_billing_items_from_pdfs(billing, emails)

        self.assertEqual(count, 1)
        self.assertEqual(billing[0]["amount_eur"], 39.90)
        self.assertEqual(billing[0]["next_renewal_date"], "2026-12-09")
        self.assertIn("[PDF]", billing[0]["notes"])


if __name__ == "__main__":
    unittest.main()
