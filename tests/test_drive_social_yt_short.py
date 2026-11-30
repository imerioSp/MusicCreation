import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import drive_social_apply as dsa


class TestDriveSocialYtShort(unittest.TestCase):
    @patch("drive_social_apply.subprocess.run")
    @patch(
        "drive_social_apply.smart_scheduler.compute_best_schedule",
        return_value=("2026-12-08T17:30:00Z", "Mar 08/12 18:30 CET"),
    )
    @patch(
        "drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule",
        return_value={"booked_datetimes": []},
    )
    def test_publish_youtube_short_passes_tz_not_market(
        self, mock_analyze, _mock_sched, mock_sub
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
        self.assertEqual(len(args), 2)
        self.assertIs(args[0], fake_yt)
        self.assertNotIn("market", kwargs)


if __name__ == "__main__":
    unittest.main()
