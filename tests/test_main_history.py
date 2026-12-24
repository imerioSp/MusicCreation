import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.support._main_fixtures import m


class TestMainHistory(unittest.TestCase):
    def test_record_youtube_ids_creates_history_atomically(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(
                    ["vid_a", "vid_b"],
                    {"display_title": "Titolo", "style": "Phonk", "bpm": 140, "thumbnail_hook": "HOOK"},
                    "Channel B",
                    published_at="2026-01-01T00:00:00+00:00",
                )
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["id"], "idea_123")
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_a", "vid_b"])
            self.assertEqual(data[0]["channel"], "Channel B")
            self.assertEqual(data[0]["yt_published_at"], "2026-01-01T00:00:00+00:00")
            self.assertFalse(list(Path(tmpdir).glob(".history.json.*.tmp")))

    def test_record_youtube_ids_updates_existing_and_dedups(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text(
                json.dumps([{"id": "idea_123", "youtube_video_ids": ["vid_a"], "title": "Old"}]),
                encoding="utf-8",
            )
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(
                    ["vid_a", "vid_b"],
                    {"display_title": "Nuovo", "style": "Phonk", "bpm": 150, "thumbnail_hook": "HOOK2"},
                    "Channel B",
                )
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_a", "vid_b"])
            self.assertEqual(data[0]["title"], "Old")
            self.assertEqual(data[0]["bpm"], 150)

    def test_record_youtube_ids_recovers_from_corrupted_history(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text("{not valid json", encoding="utf-8")
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", ""), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(["vid_x"], {"display_title": "T"}, "Channel B")
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_x"])
            self.assertTrue(data[0]["id"].startswith("manual_"))

    def test_record_youtube_ids_ignores_non_dict_history_entries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text(
                json.dumps(["junk", 42, {"id": "idea_123", "youtube_video_ids": "bad"}]),
                encoding="utf-8",
            )
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(["vid_a"], {"display_title": "T"}, "Channel B")
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(data[2]["youtube_video_ids"], ["vid_a"])

    def test_record_single_id_per_upload_merges_without_losing_previous(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(["vid_a"], {"display_title": "T"}, "Channel B")
                m._record_youtube_ids_in_history(["vid_b"], {"display_title": "T"}, "Channel B")
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_a", "vid_b"])

    def test_record_youtube_ids_noop_without_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with patch.object(m, "HISTORY_FILE", str(history_file)):
                m._record_youtube_ids_in_history([], {}, "Channel B")
            self.assertFalse(history_file.exists())


if __name__ == "__main__":
    unittest.main()
