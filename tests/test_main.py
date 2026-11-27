import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

_TMP_DIR = tempfile.TemporaryDirectory()
_DUMMY_MP4_PATH = str(Path(_TMP_DIR.name) / "fake.mp4")
Path(_DUMMY_MP4_PATH).write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")

os.environ.setdefault("GOOGLE_API_KEY", "test-key")

import main as m


class TestMain(unittest.TestCase):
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



    def test_upload_sets_ai_flag_and_assigns_best_playlist(self):
        mock_yt = MagicMock()
        mock_yt.videos().insert().execute.return_value = {"id": "vid_ai_1"}
        mock_yt.videos().insert.return_value.next_chunk.return_value = (None, {"id": "vid_ai_1"})
        mock_yt.playlists().list().execute.return_value = {
            "items": [
                {"id": "PL_PHONK", "snippet": {"title": "Italian Phonk & Drift", "description": "Phonk e meme"}},
                {"id": "PL_OTHER", "snippet": {"title": "Altro", "description": "Generico"}},
            ]
        }

        vid_id = m._upload_single_video(
            mock_yt,
            _DUMMY_MP4_PATH,
            "Test Phonk Track",
            "Descrizione test",
            ["phonk"],
            privacy="private",
            contains_ai=True,
        )
        self.assertEqual(vid_id, "vid_ai_1")
        insert_body = mock_yt.videos().insert.call_args.kwargs["body"]
        self.assertTrue(insert_body["status"]["containsSyntheticMedia"])
        self.assertIn("intelligenza artificiale", insert_body["snippet"]["description"].lower())

        pl_name = m._add_video_to_best_playlist(
            mock_yt,
            vid_id,
            {"display_title": "Test Phonk Track", "style": "Brazilian Phonk", "lyrics": ""},
            "ItPhonk",
        )
        self.assertEqual(pl_name, "Italian Phonk & Drift")
        mock_yt.playlistItems().insert.assert_called_once()


    def test_upload_sets_language_tags_500_no_sub_notify_and_ai(self):
        mock_yt = MagicMock()
        mock_yt.videos().insert().execute.return_value = {"id": "vid_lang_1"}
        mock_yt.videos().insert.return_value.next_chunk.return_value = (None, {"id": "vid_lang_1"})
        many_tags = [f"tag_{i}_" + ("x" * 35) for i in range(20)]

        vid_id = m._upload_single_video(
            mock_yt,
            _DUMMY_MP4_PATH,
            "Canzone Test",
            "Descrizione test",
            many_tags,
            privacy="private",
            contains_ai=True,
            lang_code="it",
            notify_subscribers=False,
            enable_monetization=True,
        )
        self.assertEqual(vid_id, "vid_lang_1")
        body = mock_yt.videos().insert.call_args.kwargs["body"]
        self.assertEqual(body["snippet"]["defaultLanguage"], "it")
        self.assertEqual(body["snippet"]["defaultAudioLanguage"], "it")
        self.assertFalse(body["status"]["publishToSubscriptionsFeed"])
        self.assertTrue(body["status"]["containsSyntheticMedia"])

        tags_used = body["snippet"]["tags"]
        total_len = sum(len(t) + (2 if " " in t else 0) for t in tags_used) + max(0, len(tags_used) - 1)
        self.assertLessEqual(total_len, 500)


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

    def test_record_youtube_ids_creates_history_atomically(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(
                    ["vid_a", "vid_b"],
                    {"display_title": "Titolo", "style": "Phonk", "bpm": 140, "thumbnail_hook": "HOOK"},
                    "ItPhonk",
                    published_at="2026-01-01T00:00:00+00:00",
                )
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["id"], "idea_123")
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_a", "vid_b"])
            self.assertEqual(data[0]["channel"], "ItPhonk")
            self.assertEqual(data[0]["yt_published_at"], "2026-01-01T00:00:00+00:00")
            self.assertFalse(list(Path(tmpdir).glob(".history.json.*.tmp")))

    def test_record_youtube_ids_updates_existing_and_dedups(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text(
                json.dumps([{"id": "idea_123", "youtube_video_ids": ["vid_a"], "title": "Old"}]),
                encoding="utf-8",
            )
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(
                    ["vid_a", "vid_b"],
                    {"display_title": "Nuovo", "style": "Phonk", "bpm": 150, "thumbnail_hook": "HOOK2"},
                    "ItPhonk",
                )
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_a", "vid_b"])
            self.assertEqual(data[0]["title"], "Old")
            self.assertEqual(data[0]["bpm"], 150)

    def test_record_youtube_ids_recovers_from_corrupted_history(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text("{not valid json", encoding="utf-8")
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", ""), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(["vid_x"], {"display_title": "T"}, "ItPhonk")
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["youtube_video_ids"], ["vid_x"])
            self.assertTrue(data[0]["id"].startswith("manual_"))

    def test_record_youtube_ids_ignores_non_dict_history_entries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            history_file.write_text(
                json.dumps(["junk", 42, {"id": "idea_123", "youtube_video_ids": "bad"}]),
                encoding="utf-8",
            )
            with patch.object(m, "HISTORY_FILE", str(history_file)), \
                 patch.object(m, "IDEA_ID", "idea_123"), \
                 patch.object(m, "PROMPTS_FILE", str(Path(tmpdir) / "missing_prompts.json")):
                m._record_youtube_ids_in_history(["vid_a"], {"display_title": "T"}, "ItPhonk")
                data = json.loads(history_file.read_text(encoding="utf-8"))
            self.assertEqual(data[2]["youtube_video_ids"], ["vid_a"])

    def test_record_youtube_ids_noop_without_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with patch.object(m, "HISTORY_FILE", str(history_file)):
                m._record_youtube_ids_in_history([], {}, "ItPhonk")
            self.assertFalse(history_file.exists())

if __name__ == "__main__":
    unittest.main()
