import tempfile
import unittest
from unittest.mock import patch

from tests.support._main_fixtures import m


class TestRunCreativeAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.song = {"slug": "test_track", "display_title": "Test Track"}

    def _phase_patches(self):
        """Patch delle fasi pesanti: ogni test li entra nel proprio ``with``."""
        return {
            "output": patch.object(m, "OUTPUT_DIR", self.tmp.name),
            "usage": patch.object(m, "_USAGE"),
            "p1": patch.object(m, "phase_1_generate_song", return_value=self.song),
            "p2": patch.object(m, "phase_2_cover_art_prompt", return_value="prompt"),
            "p3": patch.object(m, "phase_3_generate_cover", return_value="cover.jpg"),
            "p4": patch.object(m, "phase_4_generate_music_lyria", return_value="audio.mp3"),
            "phonk": patch.object(m, "phase_4b_create_phonk_variants"),
            "dance": patch.object(m, "phase_4b_create_dance_variants"),
            "p5": patch.object(m, "phase_5_create_promo_videos", return_value=["long.mp4"]),
            "p5b": patch.object(m, "phase_5b_create_thumbnails", return_value={"16x9": "thumb.jpg"}),
            "p6": patch.object(m, "phase_6_upload_youtube"),
        }

    def test_empty_theme_raises_and_does_nothing(self):
        with patch.object(m, "_USAGE") as usage, patch.object(m, "phase_1_generate_song") as p1:
            with self.assertRaises(ValueError):
                m.run_creative_agent("", "phonk")
        p1.assert_not_called()
        usage.log_and_persist.assert_not_called()

    def test_phonk_flow_runs_all_phases_and_logs_usage(self):
        p = self._phase_patches()
        with (
            p["output"], p["usage"] as usage, p["p1"] as p1, p["p2"] as p2, p["p3"] as p3,
            p["p4"] as p4, p["phonk"] as phonk, p["dance"] as dance, p["p5"] as p5,
            p["p5b"] as p5b, p["p6"] as p6,
        ):
            m.run_creative_agent("tema", "Brazilian Phonk")

        p1.assert_called_once_with("tema", "Brazilian Phonk", self.tmp.name)
        p2.assert_called_once_with(self.song, self.tmp.name)
        p3.assert_called_once_with("prompt", "test_track", self.tmp.name)
        p4.assert_called_once_with(self.song, self.tmp.name)
        phonk.assert_called_once_with("audio.mp3", "test_track", self.tmp.name)
        dance.assert_not_called()
        p5.assert_called_once_with("cover.jpg", "audio.mp3", self.song, self.tmp.name)
        p5b.assert_called_once_with("cover.jpg", self.song, self.tmp.name)
        p6.assert_called_once_with(
            ["long.mp4"], self.song, thumbnails={"16x9": "thumb.jpg"}, privacy="private", audio_path="audio.mp3"
        )
        usage.log_and_persist.assert_called_once()

    def test_dance_genre_uses_dance_variants(self):
        p = self._phase_patches()
        with (
            p["output"], p["usage"], p["p1"], p["p2"], p["p3"], p["p4"],
            p["phonk"] as phonk, p["dance"] as dance, p["p5"], p["p5b"], p["p6"],
        ):
            m.run_creative_agent("tema", "Eurodance")

        dance.assert_called_once()
        phonk.assert_not_called()

    def test_bonus_pack_failure_does_not_stop_upload(self):
        p = self._phase_patches()
        with (
            p["output"], p["usage"], p["p1"], p["p2"], p["p3"], p["p4"], p["phonk"], p["dance"],
            p["p5"], p["p5b"], p["p6"] as p6,
            patch.object(m.avv, "ENABLE_BONUS_VARIANTS", True),
            patch.object(m.avv, "generate_bonus_video_pack", side_effect=RuntimeError("bonus rotto")),
        ):
            m.run_creative_agent("tema", "phonk")

        p6.assert_called_once()

    def test_usage_is_logged_even_when_upload_raises(self):
        p = self._phase_patches()
        with (
            p["output"], p["usage"] as usage, p["p1"], p["p2"], p["p3"], p["p4"], p["phonk"], p["dance"],
            p["p5"], p["p5b"],
            patch.object(m, "phase_6_upload_youtube", side_effect=RuntimeError("upload rotto")),
        ):
            with self.assertRaises(RuntimeError):
                m.run_creative_agent("tema", "phonk")

        usage.log_and_persist.assert_called_once()


if __name__ == "__main__":
    unittest.main()
