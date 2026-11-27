import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

_TMP_DIR = tempfile.TemporaryDirectory()
_DUMMY_MP4_PATH = str(Path(_TMP_DIR.name) / "fake.mp4")
Path(_DUMMY_MP4_PATH).write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")

os.environ.setdefault("GOOGLE_API_KEY", "test-key")

import main as m


class TestMainUpload(unittest.TestCase):
    def test_upload_sets_ai_flag_and_assigns_best_playlist(self):
        mock_yt = MagicMock()
        mock_yt.videos().insert().execute.return_value = {"id": "vid_ai_1"}
        mock_yt.videos().insert.return_value.next_chunk.return_value = (None, {"id": "vid_ai_1"})
        mock_yt.playlists().list().execute.return_value = {
            "items": [
                {"id": "PL_PHONK", "snippet": {"title": "Italian Phonk & Drift", "description": "Phonk e meme"}},
                {"id": "PL_OTHER", "snippet": {"title": "Altro", "description": "Generico"}},
            ]
        }

        vid_id = m._upload_single_video(
            mock_yt,
            _DUMMY_MP4_PATH,
            "Test Phonk Track",
            "Descrizione test",
            ["phonk"],
            privacy="private",
            contains_ai=True,
        )
        self.assertEqual(vid_id, "vid_ai_1")
        insert_body = mock_yt.videos().insert.call_args.kwargs["body"]
        self.assertTrue(insert_body["status"]["containsSyntheticMedia"])
        self.assertIn("intelligenza artificiale", insert_body["snippet"]["description"].lower())

        pl_name = m._add_video_to_best_playlist(
            mock_yt,
            vid_id,
            {"display_title": "Test Phonk Track", "style": "Brazilian Phonk", "lyrics": ""},
            "ItPhonk",
        )
        self.assertEqual(pl_name, "Italian Phonk & Drift")
        mock_yt.playlistItems().insert.assert_called_once()


    def test_upload_sets_language_tags_500_no_sub_notify_and_ai(self):
        mock_yt = MagicMock()
        mock_yt.videos().insert().execute.return_value = {"id": "vid_lang_1"}
        mock_yt.videos().insert.return_value.next_chunk.return_value = (None, {"id": "vid_lang_1"})
        many_tags = [f"tag_{i}_" + ("x" * 35) for i in range(20)]

        vid_id = m._upload_single_video(
            mock_yt,
            _DUMMY_MP4_PATH,
            "Canzone Test",
            "Descrizione test",
            many_tags,
            privacy="private",
            contains_ai=True,
            lang_code="it",
            notify_subscribers=False,
            enable_monetization=True,
        )
        self.assertEqual(vid_id, "vid_lang_1")
        body = mock_yt.videos().insert.call_args.kwargs["body"]
        self.assertEqual(body["snippet"]["defaultLanguage"], "it")
        self.assertEqual(body["snippet"]["defaultAudioLanguage"], "it")
        self.assertFalse(body["status"]["publishToSubscriptionsFeed"])
        self.assertTrue(body["status"]["containsSyntheticMedia"])

        tags_used = body["snippet"]["tags"]
        total_len = sum(len(t) + (2 if " " in t else 0) for t in tags_used) + max(0, len(tags_used) - 1)
        self.assertLessEqual(total_len, 500)


if __name__ == "__main__":
    unittest.main()
