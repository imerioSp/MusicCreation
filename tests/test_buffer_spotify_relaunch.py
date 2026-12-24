import base64
import os
import unittest
from unittest.mock import MagicMock, patch

import buffer_spotify_relaunch as bsr


class TestBufferSpotifyRelaunch(unittest.TestCase):
    def test_build_relaunch_copies_respects_seo_rules(self):
        rel = {
            "artist": "Channel B",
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
            "artist": "Channel A",
            "title": "Chicken Potato",
            "spotify_url": "https://open.spotify.com/album/NEW123",
            "source_account": "account1@example.com",
            "promo_card": {
                "account": "account1@example.com",
                "message_id": "m1",
                "attachment_id": "a1",
                "filename": "promo.jpg",
            },
        }]
        tg_msgs = []
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_channel_a", "BUFFER_API_TOKEN_CHANNEL_B": "tok_itp"}):
            count = bsr.relaunch_releases_on_buffer(
                releases,
                already_processed_urls=set(),
                get_gmail_service_fn=lambda tok: mock_gmail,
                accounts_tokens_map={"account1@example.com": "ref_tok"},
                send_telegram_fn=tg_msgs.append,
            )

        self.assertEqual(count, 2)
        self.assertEqual(mock_post.call_count, 2)
        self.assertEqual(len(tg_msgs), 1)
        self.assertIn("instagram", tg_msgs[0])
        self.assertIn("threads", tg_msgs[0])



    @patch("buffer_spotify_relaunch.nb.buffer_graphql")
    def test_create_image_post_uses_asset_list_and_falls_back_on_metadata_error(self, mock_gql):
        mock_gql.side_effect = [
            ValueError('Buffer GraphQL errors: [{"message": "Variable \"$input\" got invalid value { type: \"post\", shouldShareToFeed: true }"}]'),
            {"createPost": {"post": {"id": "p_ok", "status": "scheduled"}}},
        ]
        res = bsr._create_image_or_text_post(
            "ch_ig", "instagram", "Caption", image_url="https://example.com/card.jpg", due_at="2026-11-28T18:00:00Z"
        )
        self.assertEqual(res["post"]["id"], "p_ok")
        first_input = mock_gql.call_args_list[0].args[1]["input"]
        self.assertEqual(first_input["assets"], [{"image": {"url": "https://example.com/card.jpg"}}])
        second_input = mock_gql.call_args_list[1].args[1]["input"]
        self.assertEqual(second_input["metadata"], {"instagram": {"type": "post"}})

    @patch("buffer_spotify_relaunch._create_image_or_text_post")
    @patch("buffer_spotify_relaunch.nb.get_buffer_channels")
    @patch("buffer_spotify_relaunch.upload_promo_card_to_drive", return_value="https://example.com/card.jpg")
    def test_channel_error_on_instagram_does_not_block_threads(self, mock_up, mock_ch, mock_post):
        mock_ch.return_value = [
            {"id": "c_ig", "service": "instagram", "name": "IG"},
            {"id": "c_th", "service": "threads", "name": "TH"},
        ]
        mock_post.side_effect = [ValueError("IG schema error"), {"post": {"id": "p_th"}}]
        mock_gmail = MagicMock()
        mock_gmail.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"JPG").decode("utf-8")
        }
        releases = [{
            "artist": "Channel A",
            "title": "Mamadou Mama-doux",
            "spotify_url": "https://open.spotify.com/album/0bEy5qsvCdk1hSk4EUWuY5",
            "source_account": "account1@example.com",
            "promo_card": {"account": "account1@example.com", "message_id": "m1", "attachment_id": "a1", "filename": "p.jpg"},
        }]
        svc_res = {}
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_channel_a", "BUFFER_API_TOKEN_CHANNEL_B": "tok_itp"}):
            count = bsr.relaunch_releases_on_buffer(
                releases, set(), lambda tok: mock_gmail, {"account1@example.com": "ref"}, service_results=svc_res
            )
        self.assertEqual(count, 1)
        self.assertTrue(svc_res["https://open.spotify.com/album/0bEy5qsvCdk1hSk4EUWuY5"].get("threads"))

    @patch("buffer_spotify_relaunch.nb.get_buffer_channels")
    def test_unsupported_allowed_service_is_skipped_without_keyerror(self, mock_ch):
        mock_ch.return_value = [{"id": "c_tt", "service": "tiktok", "name": "TT"}]
        releases = [{
            "artist": "Channel A",
            "title": "No Copy Service",
            "spotify_url": "https://open.spotify.com/album/NOCopy",
        }]
        with patch.dict(os.environ, {"BUFFER_API_TOKEN": "tok_channel_a", "BUFFER_API_TOKEN_CHANNEL_B": "tok_itp"}):
            count = bsr.relaunch_releases_on_buffer(
                releases, set(), lambda tok: MagicMock(), {}, allowed_services={"tiktok"}
            )
        self.assertEqual(count, 0)
        mock_ch.assert_called_once()

if __name__ == "__main__":
    unittest.main()
