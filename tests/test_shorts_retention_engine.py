import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import shorts_retention_engine as sre


class TestShortsRetentionEngineBlock3(unittest.TestCase):
    def test_extract_bpm_from_dict_or_lyrics(self):
        self.assertEqual(sre.extract_bpm({"bpm": 144}), 144.0)
        self.assertEqual(
            sre.extract_bpm({"lyrics": "<song_details>\n[Tempo: 152 BPM]\n</song_details>"}),
            152.0,
        )
        self.assertEqual(sre.extract_bpm({}, default_bpm=128.0), 128.0)

    def test_extract_clean_lyric_lines_strips_specs_sections_and_cues(self):
        song = {
            "lyrics": (
                "=== GEMINI MUSIC SPECIFICATIONS ===\nHard 808 Phonk 140 BPM\n\n"
                "=== GEMINI LYRICS & ARRANGEMENT ===\n"
                "<song_details>\n[Title: Saluta Antonio]\n[Tempo: 140 BPM]\n</song_details>\n"
                "[Intro: heavy bass drop]\n"
                "(whispered) Saluta Antonio subito nella notte fonda\n"
                "[Chorus]\n"
                "Bassi a palla in palestra! (808 hit)\n"
            )
        }
        chunks = sre.extract_clean_lyric_lines(song)
        joined = " ".join(chunks)
        self.assertIn("Saluta Antonio", joined)
        self.assertIn("Bassi a palla", joined)
        self.assertNotIn("Hard 808 Phonk", joined)
        self.assertNotIn("whispered", joined)
        self.assertNotIn("808 hit", joined)
        self.assertNotIn("[Chorus]", joined)
        self.assertTrue(all(len(c.split()) <= 5 for c in chunks))

    def test_snap_loop_window_aligns_to_downbeat_and_exact_bars(self):
        fps = 60
        bpm = 120.0  # 1 beat = 0.5s, 1 bar (4 beat) = 2.0s
        env = np.full(60 * fps, 0.05, dtype=np.float64)
        # Inserisce un attacco di basso netto a 10.25s (dentro +/-0.6s da raw_start=10.0s)
        env[int(10.25 * fps) : int(10.50 * fps)] = 1.0

        start_s, dur_s, n_bars = sre.snap_loop_window_to_beat(
            env, raw_start_sec=10.0, bpm=bpm, fps=fps, min_dur=15.0, max_dur=20.0, target_dur=18.0
        )
        self.assertAlmostEqual(start_s, 10.25, delta=0.05)
        self.assertEqual(n_bars, 9)  # 9 battute a 120 BPM = 18.0s esatti
        self.assertAlmostEqual(dur_s, 18.0, delta=0.02)

    def test_srt_roundtrip_and_slice_for_clip(self):
        song = {"lyrics": "=== GEMINI LYRICS & ARRANGEMENT ===\n[Chorus]\nPrima riga forte\nSeconda riga virale\nTerza riga finale\nQuarta riga epica"}
        tl = sre.build_lyric_timeline(song, total_duration_sec=40.0)
        self.assertGreaterEqual(len(tl), 4)

        with tempfile.TemporaryDirectory() as tmp:
            srt_p = os.path.join(tmp, "track_it.srt")
            sre.write_estimated_srt(tl, srt_p)
            parsed = sre.parse_srt_file(srt_p)
            self.assertEqual(len(parsed), len(tl))
            self.assertEqual(parsed[0]["text"], tl[0]["text"])

        sliced = sre.slice_lyrics_for_clip(tl, start_sec=5.0, duration_sec=18.0)
        self.assertGreater(len(sliced), 0)
        for c in sliced:
            self.assertGreaterEqual(c["start"], 0.0)
            self.assertLessEqual(c["end"], 18.0)
            self.assertGreater(c["end"], c["start"])

    def test_render_lyric_overlay_png_outputs_rgba_with_visible_safezone_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_png = os.path.join(tmp, "ov.png")
            sre.render_lyric_overlay_png("SALUTA ANTONIO FUNK", out_png, width=1080, height=1920)
            self.assertTrue(os.path.exists(out_png))
            with Image.open(out_png) as im:
                self.assertEqual(im.mode, "RGBA")
                self.assertEqual(im.size, (1080, 1920))
                arr = np.asarray(im)
                # Area centrale visibile (alpha > 0), bordi estremi vuoti (rispetta safe zone)
                self.assertGreater(int(arr[700:1150, 150:930, 3].max()), 0)
                self.assertEqual(int(arr[1750:, :, 3].max()), 0)

    def test_beat_pulse_zoompan_filter_scales_intensity_by_genre(self):
        f_phonk = sre.build_beat_pulse_zoompan_filter(140.0, fps=60, genre="Brazilian Phonk")
        f_pop = sre.build_beat_pulse_zoompan_filter(124.0, fps=60, genre="Pop Dance")
        self.assertIn("zoompan=z='1+0.046", f_phonk)
        self.assertIn("zoompan=z='1+0.028", f_pop)
        self.assertIn("d=1:s=1080x1920:fps=60", f_phonk)

    @patch("shorts_retention_engine._run_ffmpeg")
    def test_render_retention_short_clip_builds_filter_complex_and_falls_back_cleanly(self, mock_ff):
        fps = 30
        env = np.full(50 * fps, 0.2, dtype=np.float64)
        env[12 * fps : 13 * fps] = 1.0
        song = {
            "bpm": 120,
            "display_title": "Test Phonk",
            "style": "Brazilian Phonk",
            "thumbnail_hook": "BASSI ASSURDI",
            "lyrics": "=== GEMINI LYRICS & ARRANGEMENT ===\n[Chorus]\nRiga uno fuoco\nRiga due drop\nRiga tre viral",
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_mp4 = os.path.join(tmp, "short.mp4")
            res = sre.render_retention_short_clip(
                "in.mp4", env, raw_start_sec=12.0, fps=fps, output_path=out_mp4, song_data=song, genre="Brazilian Phonk"
            )
            self.assertTrue(res["fx_applied"])
            self.assertGreater(res["lyric_cues"], 0)
            cmd = mock_ff.call_args.args[0]
            self.assertIn("-filter_complex", cmd)
            fc = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("zoompan=", fc)
            self.assertIn("overlay=0:0:enable='between(t,", fc)
            af = cmd[cmd.index("-af") + 1]
            self.assertIn("afade=t=in:st=0:d=0.03", af)

            # Verifica fallback automatico se il pass FX solleva eccezione
            mock_ff.reset_mock()
            mock_ff.side_effect = [RuntimeError("ffmpeg fx error"), None]
            res_fb = sre.render_retention_short_clip(
                "in.mp4", env, raw_start_sec=12.0, fps=fps, output_path=out_mp4, song_data=song, genre="Brazilian Phonk"
            )
            self.assertFalse(res_fb["fx_applied"])
            self.assertEqual(mock_ff.call_count, 2)


if __name__ == "__main__":
    unittest.main()
