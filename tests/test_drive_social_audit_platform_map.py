"""Test per l'inclusione dei video YouTube e la priorità alle traduzioni nell'audit."""

import unittest

import drive_social_audit as dsa
import notify_buffer as nb


class TestDriveSocialAuditYouTube(unittest.TestCase):
    def test_full_youtube_video_is_eligible_only_as_youtube(self):
        candidate = {
            "dedup_key": "k",
            "artist": "Channel A",
            "video_kind": "youtube_full",
            "youtube_video_remote_path": "gdrive:root/folder/video_16x9.mp4",
        }
        eligible = dsa.check_platform_availability(candidate, {}, {"channel_a": set()}, {"channel_a"})
        self.assertEqual(eligible, ["youtube"])

    def test_vertical_short_is_eligible_as_youtube_short(self):
        candidate = {
            "dedup_key": "k",
            "artist": "Channel A",
            "video_kind": "short",
            "has_existing_yt_short": False,
        }
        eligible = dsa.check_platform_availability(candidate, {}, {"channel_a": set()}, {"channel_a"})
        self.assertEqual(eligible, ["youtube_short"])

    def test_translation_folder_marks_candidate_and_prefers_full_video(self):
        files = [
            {"Name": "2026-12-01_traduzione_16x9.mp4", "ID": "file_full"},
        ]
        candidates = dsa.extract_candidates_from_folder(
            "suno_viral_agent",
            "Channel A (Traduzioni)",
            files,
            read_text_fn=None,
        )

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertTrue(candidate["is_translation"])
        self.assertEqual(candidate["video_kind"], "youtube_full")
        self.assertEqual(candidate["youtube_video_name"], "2026-12-01_traduzione_16x9.mp4")
        self.assertTrue(candidate["youtube_video_remote_path"].endswith("2026-12-01_traduzione_16x9.mp4"))

    def test_find_drive_file_does_not_fall_back_to_full_video_as_short(self):
        files = [{"Name": "brano_16x9.mp4", "ID": "file"}]
        self.assertIsNone(
            nb.find_drive_file(
                files,
                ("short_18s", "tiktok", "9x16", "short_clipb"),
                (".mp4", ".mov"),
                allow_fallback=False,
            )
        )


if __name__ == "__main__":
    unittest.main()
