import os
import unittest
from unittest.mock import patch

import notify_grok as ng


class TestNotifyGrok(unittest.TestCase):
    def test_build_payload_matches_audio_cover_and_channel(self):
        files = [
            {"Name": "song_tiktok_9x16.mp4", "ID": "ID_TIKTOK"},
            {"Name": "song_short_18s_9x16.mp4", "ID": "ID_SHORT"},
            {"Name": "song_youtube_16x9.mp4", "ID": "ID_YT"},
            {"Name": "song_studio_24bit.wav", "ID": "ID_AUDIO"},
            {"Name": "song_cover.jpg", "ID": "ID_COVER"},
        ]
        payload = ng.build_payload(
            files=files,
            folder_name="2026-11-27_1000_test_song",
            drive_url="https://drive.google.com/drive/folders/F1",
            artist="Channel B",
            song_name="test_song",
            youtube_url="https://youtu.be/ABC123",
        )
        self.assertEqual(payload["channel"], "channel_b")
        self.assertIn("ID_AUDIO", payload["audio_drive"])
        self.assertIn("ID_COVER", payload["cover_drive"])
        self.assertIn("ID_TIKTOK", payload["tiktok_drive"])
        self.assertEqual(payload["title"], "Test Song")

    def test_main_returns_false_without_webhook(self):
        with patch.dict(os.environ, {"GROK_WEBHOOK_URL": ""}):
            self.assertFalse(ng.main())


if __name__ == "__main__":
    unittest.main()
