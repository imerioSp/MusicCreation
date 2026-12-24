import unittest
from unittest.mock import MagicMock, patch

import youtube_spotify_sync as yss


class TestYoutubeSpotifySync(unittest.TestCase):
    def test_find_matching_history_item_normalizes_accents_and_channel(self):
        history = [
            {
                "id": "1",
                "channel": "Channel A",
                "title": "10 Lei Barosanel pe Bord",
                "youtube_video_ids": ["vid_wrong_channel"],
            },
            {
                "id": "2",
                "channel": "Channel B",
                "title": "10 Lei Barosanel pe Bord (Brazilian Phonk)",
                "youtube_video_ids": ["vid_long", "vid_short"],
            },
        ]
        release = {
            "artist": "Channel B",
            "title": "10 Lei Barosănel pe Bord",
            "spotify_url": "https://open.spotify.com/album/4LC95s5ShgOCIeN8Uzxrhx",
        }
        matched = yss.find_matching_history_item(release, history)
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "2")

    def test_prepend_spotify_link_is_idempotent(self):
        url = "https://open.spotify.com/album/ABC123"
        desc1, changed1 = yss.prepend_spotify_link("Official Visualizer\n#phonk", url)
        self.assertTrue(changed1)
        self.assertTrue(desc1.startswith(f"🎧 Listen on Spotify: {url}"))

        desc2, changed2 = yss.prepend_spotify_link(desc1, url)
        self.assertFalse(changed2)
        self.assertEqual(desc1, desc2)

    def test_prepend_spotify_link_rejects_spotify_substring_in_other_host(self):
        url = "https://open.spotify.com/album/ABC123"
        desc, changed = yss.prepend_spotify_link(
            "Official: https://evil.example/open.spotify.com/album/ABC123",
            url,
        )
        self.assertTrue(changed)
        self.assertIn(url, desc)

    @patch("youtube_spotify_sync.get_youtube_service")
    def test_sync_updates_videos_marks_history_and_notifies_telegram(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid_1",
                "snippet": {
                    "title": "Tiki Taka | Brazilian Phonk",
                    "description": "Full track visualizer.",
                    "categoryId": "10",
                    "tags": ["phonk", "brazilian funk"],
                },
            }]
        }
        mock_get_yt.return_value = mock_yt

        history = [{
            "id": "h_1",
            "channel": "Channel B",
            "title": "Tiki Taka",
            "youtube_video_ids": ["vid_1"],
        }]
        releases = [{
            "artist": "Channel B",
            "title": "Tiki Taka",
            "spotify_url": "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu",
        }]
        tg_msgs = []

        changed = yss.sync_releases_to_youtube(releases, history, send_telegram_fn=tg_msgs.append)
        self.assertTrue(changed)
        self.assertTrue(history[0]["yt_spotify_synced"])
        self.assertEqual(history[0]["spotify_url"], "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu")

        update_kwargs = mock_yt.videos().update.call_args.kwargs
        self.assertEqual(update_kwargs["part"], "snippet")
        updated_desc = update_kwargs["body"]["snippet"]["description"]
        self.assertIn("https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu", updated_desc)
        self.assertEqual(update_kwargs["body"]["snippet"]["tags"], ["phonk", "brazilian funk"])
        self.assertEqual(len(tg_msgs), 1)


if __name__ == "__main__":
    unittest.main()
