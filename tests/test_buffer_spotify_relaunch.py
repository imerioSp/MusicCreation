import base64
import os
import unittest
from unittest.mock import MagicMock, patch

import buffer_spotify_relaunch as bsr


class TestBufferSpotifyRelaunch(unittest.TestCase):
    def test_build_relaunch_copies_respects_seo_rules(self):
        rel = {
            "artist": "ItPhonk",
            "title": "Tiki Taka",
            "spotify_url": "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu",
        }
        copies = bsr.build_relaunch_copies(rel)
        self.assertLessEqual(copies["instagram"].count("#"), 5)
        self.assertLessEqual(copies["threads"].count("#"), 1)
        self.assertIn("https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu", copies["threads"])

    @patch("buffer_spotify_relaunch._create_image_or_text_post", return_value={"post": {"id": "p1"}})
    @patch("buffer_spotify_relaunch.nb.get_buffer_channels")
    @patch("buffer_spotify_relaunch.upload_promo_card_to_drive", return_value="https://drive.google.com/uc?export=download&id=IMG1")
    def test_relaunch_posts_to_instagram_and_threads_skips_tiktok(self, mock_up, mock_ch, mock_post):
        mock_ch.return_value = [
            {"id": "c_ig", "service": "instagram", "name": "IG"},
            {"id": "c_th", "service": "threads", "name": "TH"},
            {"id": "c_tt", "service": "tiktok", "name": "TT"},
        ]
        mock_gmail = MagicMock()
        mock_gmail.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"FAKEJPG").decode("utf-8")
        }

        releases = [{
            "artist": "spim ai project",
            "title": "Chicken Potato",
            "spotify_url": "https://open.spotify.com/album/NEW123",
            "source_account": "imerio91@gmail.com",
            "promo_card": {
                "account": "imerio91@gmail.com",
                "message_id": "m1",
                "attachment_id": "a1",
                "filename": "promo.jpg",
            },
        }]
        tg_msgs = []
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_spim", "BUFFER_API_ITPHONK": "tok_itp"}):
            count = bsr.relaunch_releases_on_buffer(
                releases,
                already_processed_urls=set(),
                get_gmail_service_fn=lambda tok: mock_gmail,
                accounts_tokens_map={"imerio91@gmail.com": "ref_tok"},
                send_telegram_fn=tg_msgs.append,
            )

        self.assertEqual(count, 2)
        self.assertEqual(mock_post.call_count, 2)
        self.assertEqual(len(tg_msgs), 1)
        self.assertIn("instagram", tg_msgs[0])
        self.assertIn("threads", tg_msgs[0])


if __name__ == "__main__":
    unittest.main()
