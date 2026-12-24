import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

import audio_video_variants as avv
import notify_buffer as nb
import smart_scheduler as ss


class TestAudioVideoVariantsBlock2(unittest.TestCase):
    def test_select_hero_variant_by_genre(self):
        self.assertEqual(avv.select_hero_variant("Brazilian Phonk / Funk"), "slowed_reverb")
        self.assertEqual(avv.select_hero_variant("Drift Phonk"), "slowed_reverb")
        self.assertEqual(avv.select_hero_variant("Eurodance / Meme Dance"), "sped_up")
        self.assertEqual(avv.select_hero_variant("Pop / Dance"), "sped_up")

    def test_find_secondary_hook_is_well_separated_from_primary(self):
        fps = 10
        # Traccia da 90s con 2 picchi netti: uno a ~20s (primary) e uno a ~60s (secondary)
        env = np.full(90 * fps, 0.1, dtype=np.float64)
        env[20 * fps : 38 * fps] = 1.0
        env[60 * fps : 78 * fps] = 0.85

        sec = avv.find_secondary_hook_start_time(
            env, primary_start_sec=20.0, fps=fps, clip_duration=18.0, min_separation_sec=20.0
        )
        self.assertIsNotNone(sec)
        self.assertGreaterEqual(abs(sec - 20.0), 20.0)
        self.assertGreaterEqual(sec, 55.0)
        self.assertLessEqual(sec, 65.0)

        # Traccia troppo corta (<32s): nessuna clip duplicata
        short_env = np.ones(25 * fps, dtype=np.float64)
        self.assertIsNone(avv.find_secondary_hook_start_time(short_env, primary_start_sec=2.0, fps=fps))

    def test_render_variant_thumbnail_outputs_valid_16x9_jpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "cover.jpg")
            out_sr = os.path.join(tmp, "out_sr.jpg")
            out_su = os.path.join(tmp, "out_su.jpg")
            Image.new("RGB", (1000, 1000), (40, 120, 200)).save(src, "JPEG")

            avv.render_variant_thumbnail_16x9(src, out_sr, "slowed_reverb", display_title="Saluta Antonio Funk")
            avv.render_variant_thumbnail_16x9(src, out_su, "sped_up", display_title="Chicken Potato")

            for path in (out_sr, out_su):
                self.assertTrue(os.path.exists(path))
                with Image.open(path) as im:
                    self.assertEqual(im.size, (1280, 720))

    @patch("audio_video_variants.smart_scheduler.analyze_youtube_channel_schedule")
    def test_upload_bonus_assets_enforces_spacing_and_24h_gap(self, mock_sched):
        now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        main_pub = now + timedelta(days=1)
        mock_sched.return_value = {"best_hour": 19, "best_weekdays": [4, 5], "booked_datetimes": [main_pub]}

        with tempfile.TemporaryDirectory() as tmp:
            cb_file = Path(tmp) / "track_short_clipB_18s_9x16.mp4"
            var_file = Path(tmp) / "track_slowed_reverb_16x9.mp4"
            th_file = Path(tmp) / "track_slowed_reverb_thumb_16x9.jpg"
            cb_file.write_bytes(b"mp4")
            var_file.write_bytes(b"mp4")
            th_file.write_bytes(b"jpg")
            (Path(tmp) / "schedule_info.json").write_text(
                f'{{"youtube_publish_at": "{main_pub.strftime("%Y-%m-%dT%H:%M:%SZ")}"}}', encoding="utf-8"
            )
            (Path(tmp) / "youtube_links.txt").write_text("📺 Video: https://youtu.be/ORIG123\n", encoding="utf-8")

            mock_yt = MagicMock()
            upload_calls = []

            def fake_upload(yt, path, title, desc, tags, **kwargs):
                upload_calls.append({"path": path, "title": title, "desc": desc, **kwargs})
                return f"VID_{len(upload_calls)}"

            res = avv.upload_bonus_assets_to_youtube(
                {
                    "hero_kind": "slowed_reverb",
                    "clip_b_path": str(cb_file),
                    "variant_video_path": str(var_file),
                    "variant_thumb_path": str(th_file),
                },
                {"display_title": "Test Phonk", "slug": "test_phonk", "style": "Brazilian Phonk", "youtube_tags": ["phonk"]},
                "Brazilian Phonk",
                "Italian",
                tmp,
                get_youtube_service_fn=lambda g: (mock_yt, "Channel B"),
                upload_single_video_fn=fake_upload,
                add_to_playlist_fn=lambda *a, **k: "Phonk Hits",
                resolve_lang_code_fn=lambda m: "it",
                format_tags_fn=lambda t: list(t)[:10],
                media_upload_cls=MagicMock(),
            )

            self.assertEqual(res["video_ids"], ["VID_1", "VID_2"])
            self.assertIn("https://youtu.be/ORIG123", upload_calls[0]["desc"])
            self.assertIn("Slowed + Reverb", upload_calls[1]["title"])

            dt_cb = ss.parse_utc_iso(upload_calls[0]["publish_at"])
            dt_var = ss.parse_utc_iso(upload_calls[1]["publish_at"])
            self.assertGreaterEqual((dt_cb - main_pub).total_seconds(), 3 * 86400)
            self.assertGreaterEqual((dt_var - main_pub).total_seconds(), 4 * 86400)
            self.assertGreaterEqual(abs((dt_var - dt_cb).total_seconds()), 24 * 3600)
            mock_yt.thumbnails().set.assert_called_once()

            sched_saved = json.loads((Path(tmp) / "schedule_info.json").read_text(encoding="utf-8"))
            self.assertEqual(sched_saved["bonus_clip_b_publish_at"], upload_calls[0]["publish_at"])
            self.assertEqual(sched_saved["bonus_variant_publish_at"], upload_calls[1]["publish_at"])
            self.assertEqual(sched_saved["bonus_variant_kind"], "slowed_reverb")

    def test_extract_original_youtube_url_handles_truncated_and_punctuated_links(self):
        self.assertEqual(
            avv.extract_original_youtube_url("📺 Video: https://youtu.be/ORIG123\n"),
            "https://youtu.be/ORIG123",
        )
        self.assertEqual(avv.extract_original_youtube_url("https://youtu.be/"), "")
        self.assertEqual(
            avv.extract_original_youtube_url("Guarda https://youtu.be/abc_12-DE)."),
            "https://youtu.be/abc_12-DE",
        )
        self.assertEqual(
            avv.extract_original_youtube_url("https://youtu.be/FIRST\nhttps://youtu.be/SECOND"),
            "https://youtu.be/FIRST",
        )

    def test_notify_buffer_clip_b_lookup_and_copy(self):
        files_only_a = [{"Name": "song_short_18s_9x16.mp4", "ID": "ID_A"}]
        self.assertIsNone(nb.find_drive_file(files_only_a, ("short_clipb",), (".mp4",), allow_fallback=False))

        files_ab = files_only_a + [{"Name": "song_short_clipB_18s_9x16.mp4", "ID": "ID_B"}]
        found_b = nb.find_drive_file(files_ab, ("short_clipb",), (".mp4",), allow_fallback=False)
        self.assertEqual(found_b["ID"], "ID_B")

        copy_b = nb.build_clip_b_copy("Drop #fyp #italianphonk #brazilianfunk", "tiktok", "Test Track", "Channel B")
        self.assertIn("Part 2", copy_b)
        self.assertNotIn("#fyp", copy_b.lower())
        self.assertIn("#italianphonk", copy_b.lower())


if __name__ == "__main__":
    unittest.main()
