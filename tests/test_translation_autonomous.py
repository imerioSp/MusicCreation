"""Test del markup traduzioni, del routing webhook e del wiring Telegram.

Il markup standard delle idee generiche resta volutamente in
``test_generate_ideas.py`` per mantenere i due ambiti separati e isolati.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"FREE_AI_ROUTER_ENABLED": "0"})
ensure_vercel_bot_on_path()

import lyric_visualizer as lv
import translate_song_autonomous as tsa


class TestAutonomousTranslationAndVisualizer(unittest.TestCase):
    def test_generate_ideas_builds_dual_buttons_only_for_translation_ideas(self):
        import generate_ideas as gi

        tr_idea = {"id": "101_3", "channel": "spim ai project (Traduzioni)"}
        mk_tr = gi.build_idea_reply_markup(tr_idea)
        buttons = [btn for row in mk_tr["inline_keyboard"] for btn in row]
        callbacks = [b["callback_data"] for b in buttons]
        self.assertIn("approve_grok:101_3", callbacks)
        self.assertIn("approve_auto:101_3", callbacks)
        self.assertIn("reject:101_3", callbacks)

        std_idea = {"id": "101_1", "channel": "ItPhonk"}
        mk_std = gi.build_idea_reply_markup(std_idea)
        std_cbs = [b["callback_data"] for row in mk_std["inline_keyboard"] for b in row]
        self.assertIn("approve:101_1", std_cbs)
        self.assertNotIn("approve_auto:101_1", std_cbs)

    def test_webhook_routes_approve_grok_and_approve_auto_separately(self):
        from vercel_bot.api import webhook as wh

        tr_idea = {
            "id": "500_3",
            "title": "Sigma Boy (Italian Version)",
            "channel": "spim ai project (Traduzioni)",
            "genre": "Pop / Dance",
            "market": "Italian",
            "summary": "Hit virale",
            "prompt": "Upbeat pop dance 132 BPM",
        }
        call_base = {
            "id": "cb_1",
            "from": {"id": "123"},
            "message": {"chat": {"id": 999}, "message_id": 77},
        }

        with patch.object(wh, "ALLOWED_USER_ID", "123"):
            with patch.object(wh, "tg_post"):
                with patch.object(wh, "update_history_and_get_idea", return_value=(tr_idea, False)):
                    with patch.object(wh, "trigger_grok_translation", return_value=(True, "HTTP 200")) as m_grok:
                        with patch.object(wh, "trigger_autonomous_translation_workflow", return_value=(True, "spim ai project")) as m_auto:
                            wh.handle_callback({**call_base, "data": "approve_grok:500_3"})
                            m_grok.assert_called_once_with(tr_idea)
                            m_auto.assert_not_called()

                            m_grok.reset_mock()
                            wh.handle_callback({**call_base, "data": "approve_auto:500_3"})
                            m_auto.assert_called_once_with(tr_idea)
                            m_grok.assert_not_called()

    def test_lyric_visualizer_aligns_lyrics_exports_srt_and_renders_frame(self):
        lyrics = (
            "<song_details>\n[Title: Test Song]\n[Tempo: 132 BPM]\n</song_details>\n"
            "[Intro]\nSenti il ritmo che sale\n"
            "[Chorus]\nBalliamo insieme tutta la notte\n"
            "Luci al neon sopra la citta\n"
            "[Outro]\nAncora un giro fino all alba\n"
        )
        parsed = lv.parse_lyrics_lines(lyrics)
        self.assertEqual(len(parsed), 4)
        self.assertEqual(parsed[0]["section"], "Intro")
        self.assertEqual(parsed[1]["section"], "Chorus")

        # Audio sintetico 10s con 2s intro silenzioso e 8s energia vocale
        sr = 22050
        t = np.linspace(0, 10.0, sr * 10, endpoint=False, dtype=np.float32)
        wave = np.where(t >= 2.0, 0.5 * np.sin(2 * np.pi * 880 * t) + 0.4 * np.sin(2 * np.pi * 80 * t), 0.0)
        bass, bars, vocal = lv.analyze_audio_features(wave, sr, fps=10, num_bars=16)
        cues = lv.align_lyrics_to_audio(parsed, 10.0, vocal, fps=10)

        self.assertEqual(len(cues), 4)
        self.assertGreaterEqual(cues[0]["start"], 1.5)
        self.assertLessEqual(cues[-1]["end"], 10.0)
        for i in range(1, len(cues)):
            self.assertGreaterEqual(cues[i]["start"], cues[i - 1]["end"])

        with tempfile.TemporaryDirectory() as tmp:
            srt_p = lv.write_srt_file(cues, Path(tmp) / "test.srt")
            srt_txt = srt_p.read_text(encoding="utf-8")
            self.assertIn("-->", srt_txt)
            self.assertIn("Balliamo insieme tutta la notte", srt_txt)

            img_p = Path(tmp) / "cover.jpg"
            arr = np.zeros((256, 256, 3), dtype=np.uint8)
            arr[:, :128] = [240, 40, 140]
            arr[:, 128:] = [30, 180, 250]
            Image.fromarray(arr).save(img_p, "JPEG")

            renderer = lv.build_visualizer_frame_renderer(
                image_path=img_p,
                bass_env=bass,
                bars_env=bars,
                cues=cues,
                size=(360, 640),
                fps=10,
                song_title="Test Song IT",
            )
            frame = renderer(3.5)
            self.assertEqual(frame.shape, (640, 360, 3))

    def test_translation_quality_history_generates_adaptive_improvement_hints(self):
        with tempfile.TemporaryDirectory() as tmp:
            hpath = Path(tmp) / "translation_quality_history.json"
            tsa.persist_translation_run(
                {
                    "timestamp": "2026-11-29T10:00:00+00:00",
                    "slug": "test_a",
                    "text_model": "openrouter/nvidia/nemotron-3-ultra:free",
                    "overall_score": 62.0,
                    "issues": ["lines_too_long_for_overlay", "low_lyric_count", "cover_low_contrast"],
                },
                history_path=hpath,
            )
            hints = tsa.build_translation_improvement_hints(hpath)
            self.assertIn("42 caratteri", hints)
            self.assertIn("18-24 versi", hints)
            self.assertIn("contrasto cromatico", hints)

            score, issues = tsa.evaluate_translation_run(
                lyrics_text="[Chorus]\nUna riga molto molto molto lunga che supera facilmente la soglia di leggibilita del video",
                image_path=None,
                audio_duration_s=12.0,
                lyric_coverage=0.3,
            )
            self.assertIn("low_lyric_count", issues)
            self.assertIn("lines_too_long_for_overlay", issues)
            self.assertIn("audio_too_short", issues)
            self.assertLess(score, 50.0)



    def test_send_to_telegram_uses_dual_buttons_for_translation_ideas(self):
        import generate_ideas as gi

        idea = {
            "id": "999_3",
            "channel": "spim ai project (Traduzioni)",
            "priority": "ALTA",
            "title": "Baile Inolvidable (IT)",
            "genre": "Pop / Dance",
            "market": "Italian",
            "summary": "Hit virale da tradurre",
            "prompt": "Upbeat pop dance 128 BPM",
        }
        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        with patch.object(gi.requests, "post", return_value=fake_resp) as m_post:
            gi.send_to_telegram(idea)
        sent_payload = m_post.call_args.kwargs["json"]
        cbs = [
            b["callback_data"]
            for row in sent_payload["reply_markup"]["inline_keyboard"]
            for b in row
        ]
        self.assertIn("approve_grok:999_3", cbs)
        self.assertIn("approve_auto:999_3", cbs)
        self.assertIn("reject:999_3", cbs)


if __name__ == "__main__":
    unittest.main()
