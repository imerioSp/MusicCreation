import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import drive_social_apply as dsa


class TestDriveSocialApplyScheduler(unittest.TestCase):
    @patch("drive_social_apply.nb.create_buffer_post")
    @patch("drive_social_apply.nb.find_confident_instagram_audio", return_value=None)
    @patch("drive_social_apply.nb.get_buffer_scheduled_datetimes")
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
        mock_channels.return_value = [
            {"id": "ch_ig_1", "service": "instagram", "organizationId": "org_1"}
        ]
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
        mock_booked.assert_called_once_with("org_1", "ch_ig_1")
        self.assertEqual(mock_create.call_args.kwargs["due_at"], "2026-12-01T17:00:00Z")

    @patch("drive_social_apply.subprocess.run")
    @patch("main._upload_single_video", return_value="vid_yt")
    @patch("drive_social_apply.is_translation_video", return_value=True)
    @patch("main._get_youtube_service", return_value=(object(), "spim ai project"))
    @patch("drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule")
    @patch("drive_social_apply.smart_scheduler.compute_best_schedule")
    def test_publish_youtube_short_unpacks_tuple_and_passes_booked_datetimes(
        self,
        mock_sched,
        mock_analyze,
        _mock_service,
        mock_upload,
        _mock_run,
        _mock_trans,
    ):
        booked = [datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)]
        mock_analyze.return_value = {"scheduled_datetimes": booked}
        mock_sched.return_value = ("2026-12-02T17:00:00Z", "Mer 02/12 18:00 CET")

        proposal = {
            "id": "ds869c78ef59",
            "title": "Test Track",
            "artist": "spim ai project",
            "video_remote_path": "gdrive:suno_viral_agent/demo/v.mp4",
            "video_name": "demo/v.mp4",
            "copies": {"yt_title": "Test Track"},
        }

        with patch.dict("os.environ", {"YT_REFRESH_TOKEN_SPIM": "refresh-test"}):
            res = dsa._publish_youtube_short(proposal)

        self.assertTrue(res.startswith("OK"))
        self.assertIn("Mer 02/12 18:00 CET", res)
        kwargs = mock_sched.call_args.kwargs
        self.assertEqual(kwargs["booked_datetimes_utc"], booked)
        self.assertNotIn("existing_scheduled", kwargs)
        self.assertEqual(mock_upload.call_args.kwargs["publish_at"], "2026-12-02T17:00:00Z")

    @patch("drive_social_apply.subprocess.run")
    @patch("drive_social_apply.is_translation_video", return_value=True)
    @patch(
        "drive_social_apply.smart_scheduler.compute_best_schedule",
        return_value=("2026-12-08T17:30:00Z", "Mar 08/12 18:30 CET"),
    )
    @patch(
        "drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule",
        return_value={"booked_datetimes": []},
    )
    def test_publish_youtube_short_passes_tz_not_market(
        self, mock_analyze, _mock_sched, _mock_trans, mock_sub
    ):
        fake_yt = MagicMock()
        fake_mc = MagicMock()
        fake_mc._get_youtube_service.return_value = (fake_yt, "spim ai project")
        fake_mc._build_youtube_service.return_value = fake_yt
        fake_mc._upload_single_video.return_value = "short_vid_123"

        def _copyto(cmd, **_kwargs):
            Path(cmd[-1]).write_bytes(b"fake-mp4")
            return MagicMock(returncode=0)

        mock_sub.side_effect = _copyto

        proposal = {
            "id": "ds_bonito",
            "title": "Bonito Bonito En",
            "artist": "spim ai project",
            "video_name": "bonito_short_9x16.mp4",
            "video_remote_path": "gdrive:suno_viral_agent/bonito/bonito_short_9x16.mp4",
            "copies": {"yt_title": "Bonito Bonito En", "yt_description": "Desc"},
        }

        with patch.dict("sys.modules", {"main": fake_mc}), patch.dict(
            "os.environ", {"YT_REFRESH_TOKEN_SPIM": "rt-spim-test"}
        ):
            res = dsa._publish_youtube_short(proposal)

        self.assertTrue(res.startswith("OK"))
        self.assertIn("short_vid_123", res)
        args, kwargs = mock_analyze.call_args
        self.assertEqual(len(args), 1)
        self.assertIs(args[0], fake_yt)
        self.assertNotIn("market", kwargs)
        self.assertEqual(str(kwargs["tz"]), "Europe/Rome")


if __name__ == "__main__":
    unittest.main()
