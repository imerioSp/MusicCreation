import os
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from tests.support._main_fixtures import m


class TestMainContent(unittest.TestCase):
    def test_short_schedule_uses_policy_with_long_video_booked(self):
        booked = [datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)]
        calls = []

        def _fake_schedule(platform, **kwargs):
            calls.append((platform, kwargs))
            if platform == "youtube":
                return "2026-12-16T17:00:00Z", "Mer 16/12 18:00 CET"
            return "2026-12-17T16:30:00Z", "Gio 17/12 17:30 CET"

        with patch.object(
            m.smart_scheduler,
            "analyze_youtube_channel_schedule",
            return_value={"best_hour": 19, "best_weekdays": [4], "booked_datetimes": booked},
        ), patch.object(m.smart_scheduler, "compute_best_schedule", side_effect=_fake_schedule):
            out = m._compute_youtube_publish_schedule(object(), "spim ai project", "Italian", timezone.utc)

        self.assertEqual(out["long_utc"], "2026-12-16T17:00:00Z")
        self.assertEqual(out["short_utc"], "2026-12-17T16:30:00Z")
        self.assertEqual(calls[0][0], "youtube")
        self.assertEqual(calls[1][0], "youtube_short")
        self.assertEqual(
            calls[1][1]["booked_datetimes_utc"],
            booked + [datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)],
        )
        self.assertEqual(calls[1][1]["preferred_local_hour"], 19)
        self.assertEqual(calls[1][1]["preferred_weekdays"], [4])

    def test_call_with_retry_raises_after_exhaustion(self):
        with self.assertRaises(RuntimeError):
            m._call_with_retry(lambda: 1 / 0, label="div0", retries=2, delays=(0, 0))

    def test_find_hook_start_time_picks_peak(self):
        import numpy as np
        fps = 10
        bass = np.zeros(600, dtype=np.float32)  # 60 secondi
        bass[250:430] = 1.0  # picco tra 25s e 43s
        start = m._find_hook_start_time(bass, fps=fps, clip_duration=18.0)
        self.assertAlmostEqual(start, 25.0, delta=0.5)

    def test_extract_accent_color_valid_rgb(self):
        img = Image.new("RGB", (64, 64), (220, 40, 120))
        rgb = m._extract_accent_color(img)
        self.assertEqual(len(rgb), 3)
        self.assertTrue(all(0 <= c <= 255 for c in rgb))

    def test_phase_5b_create_thumbnails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cover_path = Path(tmpdir) / "test_cover.jpg"
            Image.new("RGB", (1000, 1000), (30, 180, 240)).save(cover_path, "JPEG")

            song_data = {
                "slug": "test_track",
                "display_title": "Test Track",
                "style": "Phonk",
                "thumbnail_hook": "BASSI ASSURDI",
            }
            thumbs = m.phase_5b_create_thumbnails(str(cover_path), song_data, tmpdir)

            self.assertTrue(os.path.isfile(thumbs["16x9"]))
            self.assertTrue(os.path.isfile(thumbs["9x16"]))
            with Image.open(thumbs["16x9"]) as im16:
                self.assertEqual(im16.size, (1280, 720))
            with Image.open(thumbs["9x16"]) as im9:
                self.assertEqual(im9.size, (1080, 1920))

    @patch.object(m.client.models, "generate_content")
    def test_phase_1_generate_song_outputs(self, mock_gen):
        fake_pkg = m.SongPackage(
            title="Test Viral Track!",
            bpm=140,
            key="F Minor",
            mood="Aggressive",
            music_specifications="Heavy 808s and cowbell",
            lyrics_and_arrangement="[Intro]\nDrop\n[Chorus]\nTest",
            youtube_titles=["Test Viral Track (Phonk)"],
            youtube_description="Descrizione di test",
            tiktok_caption="Caption TikTok SEO #phonk",
            instagram_caption="Caption IG SEO #phonk",
            threads_post="Che ne pensate? #aimusic",
            hashtags=["#phonk", "viral music"],
            thumbnail_hook="bassi assurdi",
        )
        mock_resp = MagicMock()
        mock_resp.parsed = fake_pkg
        mock_gen.return_value = mock_resp

        with tempfile.TemporaryDirectory() as tmpdir:
            data = m.phase_1_generate_song("Tema test", "Phonk", tmpdir)
            self.assertEqual(data["slug"], "test_viral_track")
            self.assertEqual(data["thumbnail_hook"], "BASSI ASSURDI")
            self.assertEqual(data["hashtags"], ["phonk", "viralmusic"])
            self.assertTrue((Path(tmpdir) / "test_viral_track_gemini_composition.txt").is_file())
            self.assertTrue((Path(tmpdir) / "test_viral_track_social_pack.txt").is_file())


    def test_build_end_cta_block_and_comment(self):
        block = m._build_end_cta_block(
            {"display_title": "Test Track"},
            "ItPhonk",
            is_short=True,
            related_url="https://youtu.be/LONG123",
        )
        self.assertIn("https://youtu.be/LONG123", block)
        self.assertIn("ItPhonk", block)

        mock_yt = MagicMock()
        m._post_pinned_style_comment(mock_yt, "vid_1", {"display_title": "Test Track"}, True, "https://youtu.be/LONG123")
        mock_yt.commentThreads().insert.assert_called_once()


    def test_build_chapters_and_lyrics_block(self):
        song = {
            "lyrics": (
                "=== GEMINI MUSIC SPECIFICATIONS ===\nSpec\n\n"
                "=== GEMINI LYRICS & ARRANGEMENT ===\n"
                "[Intro]\nDrop synth\n[Chorus]\nSiamo in cima\n[Verse 1]\nNuovo ritmo\n[Outro]\nFine"
            )
        }
        block = m._build_chapters_and_lyrics_block(song, audio_path="", include_lyrics=True)
        self.assertIn("Testo / Lyrics:", block)
        self.assertIn("Siamo in cima", block)
        self.assertNotIn("=== GEMINI MUSIC SPECIFICATIONS ===", block)

    def test_ai_disclosure_survives_long_description(self):
        long_desc = "Dettagli brano. " * 500
        result = m._ensure_ai_disclosure_in_description(long_desc)
        self.assertLessEqual(len(result), 5000)
        self.assertIn("intelligenza artificiale", result.lower())
        self.assertTrue(result.rstrip().endswith("(AI)."))

    def test_ai_disclosure_not_duplicated_when_present(self):
        desc = "Brano con testo. Contenuto creato con IA."
        self.assertEqual(m._ensure_ai_disclosure_in_description(desc), desc)

    def test_ai_disclosure_is_idempotent_across_repeated_updates(self):
        once = m._ensure_ai_disclosure_in_description("Descrizione breve.")
        twice = m._ensure_ai_disclosure_in_description(f"{once}\n\nCTA cross-link")
        self.assertEqual(twice.lower().count("intelligenza artificiale"), 1)
        self.assertIn("CTA cross-link", twice)
        self.assertLessEqual(len(twice), 5000)


if __name__ == "__main__":
    unittest.main()
