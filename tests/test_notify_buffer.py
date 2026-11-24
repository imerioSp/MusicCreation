import unittest
from unittest.mock import patch

import notify_buffer as nb


class TestNotifyBuffer(unittest.TestCase):
    def test_find_drive_file_prefers_short_18s(self):
        files = [
            {"Name": "song_tiktok_9x16.mp4", "ID": "ID_FULL"},
            {"Name": "song_short_18s_9x16.mp4", "ID": "ID_SHORT"},
            {"Name": "song_cover.jpg", "ID": "ID_COVER"},
        ]
        vid = nb.find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4",))
        cov = nb.find_drive_file(files, ("cover",), (".jpg",))
        self.assertEqual(vid["ID"], "ID_SHORT")
        self.assertEqual(cov["ID"], "ID_COVER")

    @patch("notify_buffer.buffer_graphql")
    def test_create_buffer_post_formats_instagram_reel(self, mock_gql):
        mock_gql.return_value = {"createPost": {"post": {"id": "post_1", "status": "scheduled"}}}
        res = nb.create_buffer_post("ch_ig", "instagram", "Test caption", video_url="https://example.com/v.mp4")
        self.assertEqual(res["post"]["id"], "post_1")
        variables = mock_gql.call_args.args[1]["input"]
        self.assertEqual(variables["metadata"]["instagram"]["type"], "reel")
        self.assertEqual(variables["assets"]["videos"][0]["url"], "https://example.com/v.mp4")

    @patch("notify_buffer.get_buffer_channels")
    def test_main_skips_itphonk(self, mock_ch):
        with patch.object(nb, "BUFFER_API_TOKEN", "tok_123"), patch.object(nb, "ARTIST", "ItPhonk"):
            nb.main()
        mock_ch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
