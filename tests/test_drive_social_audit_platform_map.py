"""Test per il mapping piattaforme in drive_social_audit."""

import unittest
from unittest.mock import patch, MagicMock


class TestDriveSocialAuditPlatformMap(unittest.TestCase):
    """Test per la formattazione delle piattaforme nel messaggio di audit."""

    @patch("drive_social_audit.load_drive_proposals")
    @patch("drive_social_audit.save_drive_proposal_incremental")
    @patch("drive_social_audit._get_drive_service")
    @patch("drive_social_audit._list_drive_files")
    def test_platform_map_includes_youtube_short(
        self,
        mock_list_files,
        mock_get_service,
        mock_save,
        mock_load,
    ):
        """Verifica che youtube_short sia mappato correttamente nel messaggio."""
        from drive_social_audit import run_audit

        mock_get_service.return_value = MagicMock()
        mock_list_files.return_value = [
            {
                "id": "file_1",
                "name": "Test Video.mp4",
                "mimeType": "video/mp4",
                "parents": ["folder_id"],
            }
        ]
        mock_load.return_value = []

        # Mock per _analyze_video_for_platforms che restituisce youtube_short
        with patch("drive_social_audit._analyze_video_for_platforms", return_value=["youtube_short"]):
            proposals = run_audit(max_proposals=1)

        self.assertEqual(len(proposals), 1)
        prop = proposals[0]
        self.assertIn("YouTube Short", prop.get("platforms_str", ""))
        self.assertEqual(prop["platforms"], ["youtube_short"])

    @patch("drive_social_audit.load_drive_proposals")
    @patch("drive_social_audit.save_drive_proposal_incremental")
    @patch("drive_social_audit._get_drive_service")
    @patch("drive_social_audit._list_drive_files")
    def test_platform_map_fallback_unknown_platform(
        self,
        mock_list_files,
        mock_get_service,
        mock_save,
        mock_load,
    ):
        """Verifica che piattaforme sconosciute usino il nome originale come fallback."""
        from drive_social_audit import run_audit

        mock_get_service.return_value = MagicMock()
        mock_list_files.return_value = [
            {
                "id": "file_2",
                "name": "Test Video.mp4",
                "mimeType": "video/mp4",
                "parents": ["folder_id"],
            }
        ]
        mock_load.return_value = []

        with patch("drive_social_audit._analyze_video_for_platforms", return_value=["unknown_platform"]):
            proposals = run_audit(max_proposals=1)

        self.assertEqual(len(proposals), 1)
        prop = proposals[0]
        self.assertIn("unknown_platform", prop.get("platforms_str", ""))


if __name__ == "__main__":
    unittest.main()
