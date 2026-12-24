import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock

import curator_crm as crm


class TestCuratorCRM(unittest.TestCase):
    def test_detects_curator_reply_updates_history_and_sends_telegram(self):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value.parsed = crm.CuratorReplyAnalysis(
            outcome="positive_added",
            summary_it="Il curatore ha aggiunto il brano in playlist!",
            should_reply=True,
            reply_body="Thanks so much for adding the track! Best, Author (Channel B)",
        )
        sent_tg = []

        all_emails = [{
            "account": "account4@example.com",
            "message_id": "msg_reply_1",
            "thread_id": "thr_123",
            "rfc_message_id": "<abc@curator.com>",
            "sender_email": "curator@phonk.com",
            "subject": 'Re: Playlist Submission for "PHONK": Channel B - "Tiki Taka"',
            "body": "Hey! Added your track to our playlist today.",
        }]
        curators_history = [{
            "to_email": "curator@phonk.com",
            "curator_name": "Phonk Boss",
            "playlist_name": "PHONK",
            "artist": "Channel B",
            "title": "Tiki Taka",
        }]
        pending_emails = [{
            "id": "m_1",
            "kind": "pitch",
            "status": "sent",
            "sender_account": "account4@example.com",
            "artist": "Channel B",
            "title": "Tiki Taka",
            "to_email": "curator@phonk.com",
        }]

        changed = crm.process_curator_replies(
            all_emails, curators_history, pending_emails, mock_client, "gemini-3.8-flash",
            lambda txt, reply_markup=None: sent_tg.append((txt, reply_markup)),
        )
        self.assertTrue(changed)
        self.assertEqual(curators_history[0]["reply_outcome"], "positive_added")
        self.assertEqual(len(pending_emails), 2)
        self.assertEqual(pending_emails[1]["kind"], "reply")
        self.assertEqual(pending_emails[1]["gmail_thread_id"], "thr_123")
        self.assertEqual(len(sent_tg), 1)
        self.assertIn("AGGIUNTO IN PLAYLIST", sent_tg[0][0])

    def test_blacklist_persists_atomically_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "blacklist.json")
            self.assertTrue(crm.add_to_curator_blacklist("Pay@Curator.com", path=path))
            self.assertFalse(crm.add_to_curator_blacklist("pay@curator.com", path=path))
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["email"], "pay@curator.com")
            self.assertEqual(crm.get_blacklisted_curator_emails(path), {"pay@curator.com"})

    def test_followup_tolerates_missing_optional_fields(self):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value.parsed = crm.FollowupDraft(
            subject="Quick bump",
            body="Hi, just checking in. Best, Author",
        )
        sent_tg = []
        eight_days_ago = int(time.time()) - (8 * 86400)
        pending_emails = [{
            "id": "m_sparse",
            "kind": "pitch",
            "status": "sent",
            "sent_at": eight_days_ago,
            "to_email": "sparse@phonk.com",
            "sender_account": None,
            "source_account": None,
            "artist": None,
            "title": None,
            "curator_name": None,
            "playlist_name": None,
        }]
        changed = crm.propose_7day_followups(
            pending_emails, [], mock_client, "gemini-3.8-flash",
            lambda txt, reply_markup=None: sent_tg.append((txt, reply_markup)),
        )
        self.assertTrue(changed)
        self.assertEqual(len(pending_emails), 2)
        self.assertEqual(pending_emails[1]["kind"], "followup")
        for field in ("sender_account", "source_account", "artist", "title", "curator_name", "playlist_name"):
            self.assertEqual(pending_emails[1][field], "")
        self.assertEqual(len(sent_tg), 1)

    def test_proposes_followup_after_7_days_without_reply(self):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value.parsed = crm.FollowupDraft(
            subject='Re: Pitch "Tiki Taka"',
            body="Hi! Just a quick bump in case you missed my track. Best, Author (Channel B)",
        )
        sent_tg = []
        eight_days_ago = int(time.time()) - (8 * 86400)

        pending_emails = [{
            "id": "m_old",
            "kind": "pitch",
            "status": "sent",
            "sent_at": eight_days_ago,
            "sender_account": "account4@example.com",
            "artist": "Channel B",
            "title": "Tiki Taka",
            "curator_name": "Quiet Curator",
            "playlist_name": "DRIFT",
            "to_email": "quiet@phonk.com",
            "subject": 'Pitch "Tiki Taka"',
            "gmail_thread_id": "thr_old",
            "rfc_message_id": "<old@example.org>",
        }]

        changed = crm.propose_7day_followups(
            pending_emails, [], mock_client, "gemini-3.8-flash",
            lambda txt, reply_markup=None: sent_tg.append((txt, reply_markup)),
        )
        self.assertTrue(changed)
        self.assertTrue(pending_emails[0]["followup_proposed"])
        self.assertEqual(len(pending_emails), 2)
        self.assertEqual(pending_emails[1]["kind"], "followup")
        self.assertEqual(len(sent_tg), 1)


if __name__ == "__main__":
    unittest.main()
