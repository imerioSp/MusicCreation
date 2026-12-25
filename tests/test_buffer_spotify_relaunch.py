import os
import unittest

from unittest.mock import patch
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

if __name__ == "__main__":
    unittest.main()
