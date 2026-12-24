import unittest

import youtube_spotify_sync as yss


class TestPart3Audit(unittest.TestCase):
    def test_spotify_sync_avoids_short_substring_false_match(self):
        history = [
            {"channel": "Channel B", "title": "Go Crazy Brazilian Phonk", "youtube_video_ids": ["vid_1"]},
            {"channel": "Channel B", "title": "Tiki Taka Funk", "youtube_video_ids": ["vid_2"]},
        ]
        # Titolo brevissimo "Go" non deve fare match automatico 0.90 su "Go Crazy Brazilian Phonk"
        self.assertIsNone(yss.find_matching_history_item({"artist": "Channel B", "title": "Go"}, history))
        matched = yss.find_matching_history_item({"artist": "Channel B", "title": "Tiki Taka"}, history)
        self.assertIsNotNone(matched)
        self.assertEqual(matched["youtube_video_ids"], ["vid_2"])


if __name__ == "__main__":
    unittest.main()
