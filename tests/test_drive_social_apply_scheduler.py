import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import drive_social_apply as dsa


class TestDriveSocialApplyScheduler(unittest.TestCase):
    @patch("drive_social_apply.nb.create_buffer_post")
    @patch("drive_social_apply.nb.find_confident_instagram_audio", return_value=None)
    @patch("drive_social_apply.smart_scheduler.get_buffer_scheduled_datetimes", return_value=[])
    @patch("drive_social_apply.smart_scheduler.compute_best_schedule")
    @patch("drive_social_apply.nb.get_buffer_channels")
    @patch("drive_social_apply._ensure_public_drive_url", return_value="https://example.com/v.mp4")
    def test_publish_on_buffer_unpacks_tuple_and_passes_booked_datetimes(
        self,
        _mock_url,
        mock_channels,
        mock_sched,
        mock_booked,
        _mock_audio,
        mock_create,
    ):
        booked = [datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)]
        mock_booked.return_value = booked
        mock_channels.return_value = [{"id": "ch_ig_1", "service": "instagram"}]
        mock_sched.return_value = ("2026-12-01T17:00:00Z", "Mar 01/12 18:00 CET")
        mock_create.return_value = {"post": {"id": "p_1"}}

        proposal = {
            "id": "ds869c78ef59",
            "title": "Test Track",
            "artist": "spim ai project",
            "video_remote_path": "gdrive:suno_viral_agent/demo/v.mp4",
            "video_drive_id": "vid123",
            "copies": {"instagram": "Caption test"},
        }

        with patch.dict("os.environ", {"BUFFER_API_TOKEN": "buf-test-token"}):
            res = dsa._publish_on_buffer(proposal, {"instagram"})

        self.assertIn("instagram", res)
        self.assertTrue(res["instagram"].startswith("OK"))
        kwargs = mock_sched.call_args.kwargs
        self.assertEqual(kwargs["booked_datetimes_utc"], booked)
        self.assertNotIn("existing_scheduled", kwargs)


if __name__ == "__main__":
    unittest.main()
