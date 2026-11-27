import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")
os.environ.setdefault("GITHUB_TOKEN", "ghp_test")
os.environ.setdefault("ALLOWED_USER_ID", "42")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

import yt_catalog_audit as yca
from api import webhook as wh


class TestYtAuditPrivatePriorityAndHelp(unittest.TestCase):
    def test_private_videos_get_higher_priority_than_public(self):
        public_weak = {
            "privacy_status": "public",
            "title": "Short",
            "description": "",
            "tags": [],
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "views": 1000,
            "views_per_day": 2.0,
            "engagement_rate": 0.06,
            "is_short": False,
        }
        private_vid = {
            "privacy_status": "private",
            "title": "Nuovo Brano Privato Ufficiale (Italian Phonk)",
            "description": "Descrizione completa con link https://open.spotify.com/album/abc #phonk #itphonk #music",
            "tags": ["phonk", "italian phonk", "brazilian funk", "gym", "drift"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "views": 0,
            "views_per_day": 0.0,
            "engagement_rate": 0.0,
            "is_short": False,
        }
        unlisted_vid = dict(private_vid, privacy_status="unlisted")

        self.assertGreater(yca.opportunity_score(private_vid), yca.opportunity_score(public_weak))
        self.assertGreater(yca.opportunity_score(private_vid), 0)
        self.assertEqual(yca.opportunity_score(unlisted_vid), -1)

    def test_increased_proposal_limits(self):
        self.assertGreaterEqual(yca.MAX_TOTAL_PROPOSALS, 20)
        self.assertGreaterEqual(yca.MAX_PROPOSALS_PER_CHANNEL, 10)

    @patch("api.webhook.tg_post")
    def test_help_menu_includes_costi(self, mock_tg):
        wh.handle_help_command(10)
        mock_tg.assert_called_once()
        sent_text = mock_tg.call_args.args[1]["text"]
        self.assertIn("/costi", sent_text)


if __name__ == "__main__":
    unittest.main()
