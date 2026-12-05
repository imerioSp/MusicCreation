"""Test per la pubblicazione Drive con priorità alle traduzioni."""

import unittest
from unittest.mock import patch

import drive_social_apply as dsa


class TestRunDriveSocialApply(unittest.TestCase):
    @patch("drive_social_apply.apply_proposal")
    @patch("drive_social_apply.load_json_safe")
    def test_prioritize_translations_first(self, mock_load, mock_apply):
        mock_load.return_value = [
            {
                "id": "normal",
                "title": "Video Normale",
                "folder": "ItPhonk",
                "status": "pending",
                "eligible_platforms": ["youtube"],
            },
            {
                "id": "trans",
                "title": "Traduzione",
                "folder": "spim ai project (Traduzioni)",
                "status": "pending",
                "eligible_platforms": ["youtube"],
            },
        ]
        mock_apply.return_value = {"status": "applied"}

        msg = dsa.run_drive_social_apply(prioritize_translations=True, include_youtube=True)

        self.assertEqual([c.args[0] for c in mock_apply.call_args_list], ["trans", "normal"])
        mock_apply.assert_any_call("trans", mode="all")
        self.assertIn("2 pubblicati", msg)

    @patch("drive_social_apply.apply_proposal")
    @patch("drive_social_apply.load_json_safe")
    def test_include_youtube_false_skips_youtube_only(self, mock_load, mock_apply):
        mock_load.return_value = [
            {
                "id": "yt",
                "title": "Solo YouTube",
                "status": "pending",
                "eligible_platforms": ["youtube"],
            },
            {
                "id": "tt",
                "title": "Solo TikTok",
                "status": "pending",
                "eligible_platforms": ["tiktok"],
            },
        ]
        mock_apply.return_value = {"status": "applied"}

        msg = dsa.run_drive_social_apply(prioritize_translations=False, include_youtube=False)

        self.assertEqual([c.args[0] for c in mock_apply.call_args_list], ["tt"])
        mock_apply.assert_called_once_with("tt", mode="social")
        self.assertIn("1 saltati", msg)

    def test_is_translation_video(self):
        self.assertTrue(dsa.is_translation_video({"folder": "spim ai project (Traduzioni)"}))
        self.assertTrue(dsa.is_translation_video({"title": "English translation"}))
        self.assertFalse(dsa.is_translation_video({"folder": "ItPhonk", "title": "Drop"}))
