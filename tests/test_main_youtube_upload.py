import tempfile
import unittest
from datetime import timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._main_fixtures import m


class _FakeQuota:
    max_units = 100_000

    def __init__(self, affordable=True):
        self.affordable = affordable

    def can_afford(self, cost):
        return self.affordable

    def consume(self, cost, label=""):
        return cost

    def remaining(self):
        return self.max_units


class TestPhase6UploadYouTube(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.song = {
            "slug": "test_track",
            "display_title": "Test Track",
            "style": "Phonk",
            "youtube_title": "Test Track (Phonk)",
            "youtube_description": "Descrizione del brano",
            "hashtags": ["phonk", "drift"],
            "lyrics": "",
        }
        self.yt = MagicMock()
        self.schedule = ("2026-01-05T19:00:00Z", "Lun 05/01 20:00 CET")

    def _run(self, videos, quota=None, upload=None, thumbnails=None):
        quota = quota or _FakeQuota()
        upload = upload or MagicMock(return_value="vid1")
        with patch.object(m, "OUTPUT_DIR", self.tmp.name), \
                patch.object(m, "ARTIST_NAME", "ItPhonk"), \
                patch.object(m, "_get_youtube_service", return_value=(self.yt, "ItPhonk")) as get_yt, \
                patch.object(m.smart_scheduler, "resolve_timezone", return_value=timezone.utc), \
                patch.object(m.smart_scheduler, "analyze_youtube_channel_schedule",
                             return_value={"best_hour": 20, "best_weekdays": [0], "booked_datetimes": []}), \
                patch.object(m.smart_scheduler, "compute_best_schedule", return_value=self.schedule) as compute, \
                patch.object(m, "atomic_write_json") as write_json, \
                patch.object(m, "YouTubeQuotaGuard", return_value=quota), \
                patch.object(m, "_upload_single_video", upload) as upload_mock, \
                patch.object(m, "_add_video_to_best_playlist", return_value="Italian Phonk & Drift"), \
                patch.object(m, "_build_chapters_and_lyrics_block", return_value=""), \
                patch.object(m, "_post_pinned_style_comment") as comment, \
                patch.object(m, "_record_youtube_ids_in_history") as history:
            m.phase_6_upload_youtube(videos, self.song, thumbnails=thumbnails, privacy="private", audio_path="")
        return {
            "get_yt": get_yt,
            "compute": compute,
            "write_json": write_json,
            "upload": upload_mock,
            "comment": comment,
            "history": history,
        }

    def test_no_videos_does_nothing(self):
        calls = self._run([])
        calls["get_yt"].assert_not_called()
        calls["write_json"].assert_not_called()
        calls["history"].assert_not_called()

    def test_long_video_uploads_with_long_schedule_and_records_history(self):
        calls = self._run(["output/long_16x9.mp4"])

        kwargs = calls["upload"].call_args.kwargs
        self.assertEqual(kwargs["publish_at"], self.schedule[0])
        self.assertEqual(kwargs["privacy"], "private")
        self.assertTrue(kwargs["contains_ai"])
        self.assertFalse(kwargs["notify_subscribers"])

        info_path, info = calls["write_json"].call_args.args
        self.assertTrue(str(info_path).endswith("schedule_info.json"))
        self.assertEqual(info["youtube_publish_at"], self.schedule[0])
        self.assertIn("short_publish_at", info)
        self.assertIn("short_publish_label", info)

        links = (Path(self.tmp.name) / "youtube_links.txt").read_text(encoding="utf-8")
        self.assertIn("Video (ItPhonk ->", links)
        self.assertIn("https://youtu.be/vid1", links)
        calls["history"].assert_called_once_with(["vid1"], self.song, "ItPhonk", published_at=self.schedule[0])
        calls["comment"].assert_called_once()

    def test_short_video_gets_shorts_title_and_url(self):
        calls = self._run(["output/short_9x16.mp4"])

        title = calls["upload"].call_args.args[2]
        self.assertIn("#Shorts", title)
        links = (Path(self.tmp.name) / "youtube_links.txt").read_text(encoding="utf-8")
        self.assertIn("Short (ItPhonk ->", links)
        self.assertIn("https://youtube.com/shorts/vid1", links)

    def test_quota_exhausted_skips_upload_and_history_is_empty(self):
        calls = self._run(["output/long_16x9.mp4"], quota=_FakeQuota(affordable=False))

        calls["upload"].assert_not_called()
        calls["comment"].assert_not_called()
        calls["history"].assert_called_once_with([], self.song, "ItPhonk", published_at=self.schedule[0])

    def test_failed_upload_does_not_stop_the_next_one(self):
        upload = MagicMock(side_effect=[RuntimeError("boom"), "vid2"])
        calls = self._run(["output/a_16x9.mp4", "output/b_16x9.mp4"], upload=upload)

        self.assertEqual(calls["upload"].call_count, 2)
        calls["history"].assert_called_once_with(["vid2"], self.song, "ItPhonk", published_at=self.schedule[0])


if __name__ == "__main__":
    unittest.main()
