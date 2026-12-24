import unittest
from unittest.mock import patch

import drive_social_apply as dsa


class TestDriveSocialApplyLink(unittest.TestCase):
    @patch("drive_social_apply._publish_on_buffer", return_value={"instagram": "OK: postato"})
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_uses_video_drive_id_when_drive_id_missing(self, mock_load, mock_save, mock_verify, mock_publish):
        mock_load.side_effect = [
            [{
                "id": "p1",
                "dedup_key": "dk1",
                "title": "Test Video",
                "folder": "Channel B",
                "status": "pending",
                "eligible_platforms": ["instagram"],
                "video_drive_id": "DRIVEFILE12345",
                "platform_captions": {"instagram": "ciao"},
            }],
            {"posts": []},
        ]

        res = dsa.apply_proposal("p1", mode="all")

        mock_verify.assert_called_once()
        called_link = mock_verify.call_args.args[0]
        self.assertIn("DRIVEFILE12345", called_link)
        self.assertEqual(res.get("status"), "applied")
        self.assertNotIn("link Drive mancante", str(res.get("last_outcomes")))

    @patch("drive_social_apply._publish_youtube_full", return_value="OK: youtube")
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_youtube_prefers_youtube_video_drive_id(self, mock_load, mock_save, mock_verify, mock_pub_yt):
        mock_load.side_effect = [
            [{
                "id": "p2",
                "dedup_key": "dk2",
                "title": "YT Video",
                "folder": "Channel B",
                "status": "pending",
                "eligible_platforms": ["youtube"],
                "video_drive_id": "GENERIC12345",
                "youtube_video_drive_id": "YTFILE12345",
            }],
            {"posts": []},
        ]

        res = dsa.apply_proposal("p2", mode="youtube")

        called_link = mock_verify.call_args.args[0]
        self.assertIn("YTFILE12345", called_link)
        self.assertEqual(res.get("status"), "applied")


if __name__ == "__main__":
    unittest.main()
