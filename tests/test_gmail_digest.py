import base64
import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import gmail_digest as gd


class TestGmailDigest(unittest.TestCase):
    def test_detect_distrokid_channel_b_and_channel_a_with_promocard(self):
        emails = [
            {
                "account": "account1@example.com",
                "message_id": "msg_spot_1",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Sei online! "Tiki Taka" è su Spotify',
                "body": "Artista: Channel B\nTitolo dell'album: Tiki Taka\nhttps://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu",
                "attachments": [],
            },
            {
                "account": "account1@example.com",
                "message_id": "msg_card_1",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Here\'s "Tiki Taka" on a CD',
                "body": "Promo card",
                "attachments": [
                    {"filename": "distrokid_promocard_Tiki_Taka.jpg", "attachment_id": "att_1", "mime_type": "image/jpeg"}
                ],
            },
            {
                "account": "account3@example.com",
                "message_id": "msg_spot_2",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Sei online! "Meme Fever" è su Spotify',
                "body": "Artista: Channel A\nTitolo dell'album: Meme Fever\nhttps://open.spotify.com/album/0bEy5qsvCdk1hSk4EUWuY5",
                "attachments": [],
            },
        ]

        releases = gd.detect_distrokid_spotify(emails)
        self.assertEqual(len(releases), 2)

        r1, r2 = releases[0], releases[1]
        self.assertEqual(r1["artist"], "Channel B")
        self.assertEqual(r1["sender_account"], "account4@example.com")
        self.assertIn("Phonk", r1["genre"])
        self.assertIsNotNone(r1["promo_card"])
        self.assertEqual(r1["promo_card"]["filename"], "distrokid_promocard_Tiki_Taka.jpg")

        self.assertEqual(r2["artist"], "Channel A")
        self.assertEqual(r2["sender_account"], "account3@example.com")
        self.assertIn("Hard Techno", r2["genre"])
        self.assertIsNone(r2["promo_card"])

    def test_extract_body_and_attachments(self):
        encoded = base64.urlsafe_b64encode(b"Ciao mondo Spotify").decode("utf-8")
        payload = {
            "mimeType": "multipart/mixed",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": encoded}},
                {"mimeType": "image/jpeg", "filename": "promo.jpg", "body": {"attachmentId": "ATT123"}},
            ],
        }
        body, atts = gd.extract_body_and_attachments(payload)
        self.assertEqual(body, "Ciao mondo Spotify")
        self.assertEqual(len(atts), 1)
        self.assertEqual(atts[0]["attachment_id"], "ATT123")

    @patch("gmail_digest.send_telegram_html")
    @patch("gmail_digest.run_subprompt_3_curators")
    @patch("gmail_digest.run_subprompt_2_billing")
    @patch("gmail_digest.run_subprompt_1_digest")
    @patch("gmail_digest.fetch_unread_last_24h")
    def test_main_blocks_curators_contacted_within_30_days(
        self, mock_fetch, mock_p1, mock_p2, mock_p3, mock_tg
    ):
        mock_fetch.side_effect = [
            [
                {
                    "account": "account1@example.com",
                    "message_id": "m1",
                    "from": "mailbot@distrokid.com",
                    "subject": 'Sei online! "Test Track" è su Spotify',
                    "snippet": "Spotify",
                    "body": "Artista: Channel B\nTitolo dell'album: Test Track\nhttps://open.spotify.com/album/ABC123456",
                    "attachments": [],
                }
            ],
            [], [], [],
        ]
        mock_p1.return_value = {"digest_html": "<b>OK</b>", "billing_items": []}
        # Gemini prova a proporre un curatore già in blacklist (<30gg) e uno nuovo
        mock_p3.return_value = [
            {
                "curator_name": "Old Curator",
                "playlist_name": "PHONK OLD",
                "to_email": "recent@curator.com",
                "subject": "Sub old",
                "body": "Body old",
            },
            {
                "curator_name": "Fresh Curator",
                "playlist_name": "PHONK NEW",
                "to_email": "fresh@curator.com",
                "subject": "Sub new",
                "body": "Body new",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            hist_path = os.path.join(tmp, "curators_history.json")
            pend_path = os.path.join(tmp, "pending_emails.json")
            now = int(time.time())
            # Uno recente (5 giorni fa -> bloccato) e uno vecchio (45 giorni fa -> sbloccato)
            with open(hist_path, "w", encoding="utf-8") as f:
                json.dump([
                    {"to_email": "recent@curator.com", "timestamp": now - 5 * 86400},
                    {"to_email": "expired@curator.com", "timestamp": now - 45 * 86400},
                ], f)
            with open(pend_path, "w", encoding="utf-8") as f:
                json.dump([], f)

            unsub_path = os.path.join(tmp, "pending_unsubscribes.json")
            subs_path = os.path.join(tmp, "subscriptions.json")
            with open(unsub_path, "w", encoding="utf-8") as f:
                json.dump([], f)
            with open(subs_path, "w", encoding="utf-8") as f:
                json.dump([], f)

            dk_path = os.path.join(tmp, "distrokid_processed.json")
            with open(dk_path, "w", encoding="utf-8") as f:
                json.dump({}, f)
            with patch.object(gd, "ACCOUNTS", [
                ("account1@example.com", "t1"),
                ("account2@example.com", "t2"),
                ("account3@example.com", "t3"),
                ("account4@example.com", "t4"),
            ]), patch.object(gd, "CURATORS_HISTORY_FILE", hist_path), \
                 patch.object(gd, "PENDING_EMAILS_FILE", pend_path), \
                 patch.object(gd, "PENDING_UNSUBS_FILE", unsub_path), \
                 patch.object(gd, "SUBSCRIPTIONS_FILE", subs_path), \
                 patch.object(gd, "DISTROKID_PROCESSED_FILE", dk_path), \
                 patch("usage_tracker.USAGE_LOG_FILE", os.path.join(tmp, "ai_usage_log.json")):
                gd.main()

            # Sotto-prompt 2 non deve partire se billing_items è vuoto
            mock_p2.assert_not_called()
            # Verifica blacklist passata a Gemini (solo recent@, non expired@)
            passed_excluded = mock_p3.call_args[0][1]
            self.assertIn("recent@curator.com", passed_excluded)
            self.assertNotIn("expired@curator.com", passed_excluded)

            # Solo fresh@curator.com deve essere salvato in pending_emails.json
            with open(pend_path, "r", encoding="utf-8") as f:
                pending = json.load(f)
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["to_email"], "fresh@curator.com")
            self.assertEqual(pending[0]["sender_account"], "account4@example.com")



    def test_detect_distrokid_html_href_and_intl_spotify_url(self):
        long_pad = "Newsletter header " * 140  # > 2500 caratteri prima del link
        html_raw = (
            f"<html><body><p>{long_pad}</p>"
            f'<p>Artista: Channel B<br>Titolo: Turbo Drift</p>'
            f'<a href="https://open.spotify.com/intl-it/album/XYZ987654321">Ascolta su Spotify</a>'
            f"</body></html>"
        )
        encoded = base64.urlsafe_b64encode(html_raw.encode("utf-8")).decode("utf-8")
        full_body, atts = gd.extract_body_and_attachments({
            "mimeType": "text/html",
            "body": {"data": encoded},
        })
        emails = [{
            "account": "account1@example.com",
            "message_id": "m_html_1",
            "from": "DistroKid <mailbot@distrokid.com>",
            "subject": 'Sei online! "Turbo Drift" è su Spotify',
            "body": full_body[:1800],
            "full_text": full_body,
            "attachments": atts,
        }]
        releases = gd.detect_distrokid_spotify(emails)
        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["spotify_url"], "https://open.spotify.com/album/XYZ987654321")
        self.assertEqual(releases[0]["artist"], "Channel B")
        self.assertEqual(releases[0]["title"], "Turbo Drift")

if __name__ == "__main__":
    unittest.main()
