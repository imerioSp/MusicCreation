import unittest

import youtube_spotify_sync as yss
import yt_drive_matcher as ydm


class TestPart3Audit(unittest.TestCase):
    def test_detect_srt_language_avoids_false_positives_in_song_titles(self):
        self.assertEqual(ydm.detect_srt_language("gata_only_it_lyrics.srt", fallback_lang="en"), "it")
        self.assertEqual(ydm.detect_srt_language("track_cs.srt", fallback_lang="it"), "cs")
        self.assertEqual(ydm.detect_srt_language("de_la_noche.srt", fallback_lang="es"), "es")
        self.assertEqual(ydm.detect_srt_language("do_it_now.srt", fallback_lang="en"), "en")
        self.assertEqual(ydm.detect_srt_language("el_chombo_remix.srt", fallback_lang="es"), "es")
        self.assertEqual(ydm.detect_srt_language("song_(fr)_final.srt", fallback_lang="it"), "fr")

    def test_spotify_sync_avoids_short_substring_false_match(self):
        history = [
            {"channel": "ItPhonk", "title": "Go Crazy Brazilian Phonk", "youtube_video_ids": ["vid_1"]},
            {"channel": "ItPhonk", "title": "Tiki Taka Funk", "youtube_video_ids": ["vid_2"]},
        ]
        # Titolo brevissimo "Go" non deve fare match automatico 0.90 su "Go Crazy Brazilian Phonk"
        self.assertIsNone(yss.find_matching_history_item({"artist": "ItPhonk", "title": "Go"}, history))
        matched = yss.find_matching_history_item({"artist": "ItPhonk", "title": "Tiki Taka"}, history)
        self.assertIsNotNone(matched)
        self.assertEqual(matched["youtube_video_ids"], ["vid_2"])


if __name__ == "__main__":
    unittest.main()
