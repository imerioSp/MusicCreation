"""Test per la pubblicazione YouTube in drive_social_apply con priorità traduzioni."""

import unittest
from unittest.mock import patch, MagicMock, PropertyMock
from datetime import datetime, timezone


class TestDriveSocialApplyYouTube(unittest.TestCase):
    """Test per run_drive_social_apply con include_youtube=True e prioritize_translations=True."""

    @patch("drive_social_apply.load_drive_proposals")
    @patch("drive_social_apply.save_drive_proposal_incremental")
    @patch("drive_social_apply.is_translation_video")
    @patch("drive_social_apply._get_youtube_service")
    @patch("drive_social_apply._upload_single_video")
    @patch("drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule")
    @patch("drive_social_apply.smart_scheduler.compute_best_schedule")
    def test_prioritize_translations_orders_first(
        self,
        mock_compute_schedule,
        mock_analyze,
        mock_upload,
        mock_get_yt_service,
        mock_is_translation,
        mock_save,
        mock_load,
    ):
        """Verifica che i video di tipo traduzione vengano processati per primi."""
        # Setup: due proposte, una traduzione e una no
        translation_proposal = {
            "id": "prop_1",
            "title": "Traduzione Test",
            "video_path": "/path/traduzione.mp4",
            "platforms": ["youtube"],
            "type": "traduzione",
            "status": "pending",
        }
        normal_proposal = {
            "id": "prop_2",
            "title": "Video Normale",
            "video_path": "/path/normale.mp4",
            "platforms": ["youtube"],
            "type": "video_youtube",
            "status": "pending",
        }
        mock_load.return_value = [translation_proposal, normal_proposal]
        mock_is_translation.side_effect = [True, False]
        mock_get_yt_service.return_value = (MagicMock(), "test channel")
        mock_analyze.return_value = {"scheduled_datetimes": []}
        mock_compute_schedule.return_value = (
            "2026-12-01T17:00:00Z",
            "Mar 01/12 18:00 CET",
        )
        mock_upload.return_value = "video_id_123"

        from drive_social_apply import run_drive_social_apply
        result = run_drivesocial_apply(prioritize_translations=True, include_youtube=True)

        # Verifica che is_translation_video sia stato chiamato per entrambe
        self.assertEqual(mock_is_translation.call_count, 2)
        # Verifica ordine di chiamata: prima la traduzione
        first_call_args = mock_upload.call_args_list[0].kwargs
        self.assertEqual(first_call_args["video_path"], "/path/traduzione.mp4")

    @patch("drive_social_apply.load_drive_proposals")
    @patch("drive_social_apply.save_drive_proposal_incremental")
    @patch("drive_social_apply.is_translation_video")
    @patch("drive_social_apply._get_youtube_service")
    @patch("drive_social_apply._upload_single_video")
    @patch("drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule")
    @patch("drive_social_apply.smart_scheduler.compute_best_schedule")
    def test_include_youtube_false_skips_youtube(
        self,
        mock_compute_schedule,
        mock_analyze,
        mock_upload,
        mock_get_yt_service,
        mock_is_translation,
        mock_save,
        mock_load,
    ):
        """Verifica che include_youtube=False salti i video YouTube."""
        youtube_proposal = {
            "id": "prop_yt",
            "title": "Video YouTube",
            "video_path": "/path/yt.mp4",
            "platforms": ["youtube"],
            "type": "video_youtube",
            "status": "pending",
        }
        tiktok_proposal = {
            "id": "prop_tt",
            "title": "Video TikTok",
            "video_path": "/path/tt.mp4",
            "platforms": ["tiktok"],
            "type": "video_youtube",
            "status": "pending",
        }
        mock_load.return_value = [youtube_proposal, tiktok_proposal]
        mock_is_translation.return_value = False

        from drive_social_apply import run_drive_social_apply
        result = run_drive_social_apply(prioritize_translations=True, include_youtube=False)

        # YouTube non deve essere processato
        mock_upload.assert_not_called()
        # TikTok dovrebbe essere processato (se c'è logica per altre piattaforme)
        # Qui verifichiamo solo che YouTube sia saltato

    @patch("drive_social_apply.load_drive_proposals")
    @patch("drive_social_apply.save_drive_proposal_incremental")
    @patch("drive_social_apply.is_translation_video")
    @patch("drive_social_apply._get_youtube_service")
    @patch("drive_social_apply._upload_single_video")
    @patch("drive_social_apply.smart_scheduler.analyze_youtube_channel_schedule")
    @patch("drive_social_apply.smart_scheduler.compute_best_schedule")
    def test_youtube_short_platform_handled(
        self,
        mock_compute_schedule,
        mock_analyze,
        mock_upload,
        mock_get_yt_service,
        mock_is_translation,
        mock_save,
        mock_load,
    ):
        """Verifica che youtube_short sia gestito come piattaforma YouTube."""
        short_proposal = {
            "id": "prop_short",
            "title": "YouTube Short",
            "video_path": "/path/short.mp4",
            "platforms": ["youtube_short"],
            "type": "video_youtube",
            "status": "pending",
        }
        mock_load.return_value = [short_proposal]
        mock_is_translation.return_value = False
        mock_get_yt_service.return_value = (MagicMock(), "test channel")
        mock_analyze.return_value = {"scheduled_datetimes": []}
        mock_compute_schedule.return_value = (
            "2026-12-01T17:00:00Z",
            "Mar 01/12 18:00 CET",
        )
        mock_upload.return_value = "short_id_456"

        from drive_social_apply import run_drive_social_apply
        result = run_drive_social_apply(prioritize_translations=True, include_youtube=True)

        mock_upload.assert_called_once()
        call_kwargs = mock_upload.call_args.kwargs
        self.assertEqual(call_kwargs["video_path"], "/path/short.mp4")


if __name__ == "__main__":
    unittest.main()

