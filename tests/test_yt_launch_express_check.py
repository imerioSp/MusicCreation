import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")
os.environ.setdefault("GITHUB_TOKEN", "ghp_test")
os.environ.setdefault("ALLOWED_USER_ID", "42")

import yt_catalog_audit as yca
import yt_launch_express_check as yle
from api import webhook as wh


class TestYtLaunchExpressCheck(unittest.TestCase):
    def _make_video(self, vid, channel, age_hours, views, is_short=False, eng=0.04, now=None):
        now = now or datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        pub = (now - timedelta(hours=age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        vpd = round(views / max(0.5, age_hours / 24.0), 2)
        return {
            "channel": channel,
            "video_id": vid,
            "title": f"Track {vid}",
            "description": "Descrizione completa di esempio con #phonk #itphonk #music " + ("x" * 160),
            "tags": ["phonk", "brazilian funk", "itphonk", "drift", "gym", "bass", "meme", "viral"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "published_at": pub,
            "privacy_status": "public",
            "duration_s": 20 if is_short else 150,
            "is_short": is_short,
            "views": views,
            "likes": int(views * eng),
            "comments": 2,
            "views_per_day": vpd,
            "engagement_rate": eng,
        }

    def test_detect_stage_windows_48h_7d_30d(self):
        self.assertIsNone(yle.detect_stage_for_age(12.0))
        self.assertEqual(yle.detect_stage_for_age(48.0)["stage"], "48h")
        self.assertIsNone(yle.detect_stage_for_age(100.0))
        self.assertEqual(yle.detect_stage_for_age(168.0)["stage"], "7d")
        self.assertIsNone(yle.detect_stage_for_age(400.0))
        self.assertEqual(yle.detect_stage_for_age(720.0)["stage"], "30d")
        self.assertIsNone(yle.detect_stage_for_age(1000.0))

    @patch("yt_launch_express_check.yca.send_proposal_card")
    @patch("yt_launch_express_check.yca.tg_post")
    @patch("yt_launch_express_check._call_generate_thumbnail", return_value=None)
    @patch("yt_launch_express_check._call_generate_proposal")
    def test_run_express_checks_proposes_underperformers_alerts_breakout_and_deduplicates(
        self, mock_gen, mock_thumb, mock_tg, mock_card
    ):
        now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        mock_gen.return_value = yca.VideoOptimizationProposal(
            rationale="Partenza sotto mediana 48h -> nuovo titolo e cover CTR.",
            new_title="NEW VIRAL PHONK HIT 🔥",
            new_description="Desc ottimizzata #phonk #itphonk #brazilianfunk",
            new_tags=["phonk", "itphonk", "brazilian funk"],
            new_hashtags=["phonk", "itphonk", "brazilianfunk"],
            category_id="10",
            default_language="it",
            default_audio_language="it",
            suggest_new_thumbnail=True,
            thumbnail_prompt="High contrast neon phonk cover, no text",
        )

        # Baseline canale itphonk 16:9: mediana ~50 views/gg
        catalog = [
            self._make_video("base1", "itphonk", age_hours=1200, views=2500, now=now),  # 50/gg
            self._make_video("base2", "itphonk", age_hours=1200, views=2400, now=now),  # 48/gg
            self._make_video("base3", "itphonk", age_hours=1200, views=2600, now=now),  # 52/gg
            # 1) Video 48h sotto mediana (10 views in 48h = 5/gg vs 50/gg -> 10%)
            self._make_video("v_48h_low", "itphonk", age_hours=48, views=10, now=now),
            # 2) Video 7d breakout (700 views in 7gg = 100/gg vs 50/gg -> 200%)
            self._make_video("v_7d_hit", "itphonk", age_hours=168, views=700, now=now),
            # 3) Video 30d sleeping gem (views 35/gg < 50/gg, engagement 0.12 >> 0.04)
            self._make_video("v_30d_gem", "itphonk", age_hours=720, views=1050, eng=0.12, now=now),
            # 4) Video 48h on track (45/gg vs 50/gg -> 90%)
            self._make_video("v_48h_ok", "itphonk", age_hours=48, views=90, now=now),
        ]

        proposals = []
        checks_state = {}
        stats = yle.run_express_checks(catalog, proposals, checks_state, {"version": 1, "guidelines": {}}, now_utc=now)

        self.assertEqual(stats["proposed"], 2)  # v_48h_low + v_30d_gem
        self.assertEqual(stats["breakouts"], 1)  # v_7d_hit
        self.assertEqual(stats["on_track"], 1)   # v_48h_ok
        self.assertEqual(mock_card.call_count, 2)
        self.assertEqual(mock_tg.call_count, 1)  # breakout alert

        # Verifica resa scheda Telegram Express (<1024 char su foto)
        p48 = next(p for p in proposals if p["video_id"] == "v_48h_low")
        card_html = yca.build_proposal_html(p48, is_photo=True)
        self.assertIn("CHECK EXPRESS 48H", card_html)
        self.assertLessEqual(len(card_html), 1024)

        # Seconda esecuzione identica: zero duplicati!
        stats2 = yle.run_express_checks(catalog, proposals, checks_state, {"version": 1, "guidelines": {}}, now_utc=now)
        self.assertEqual(stats2["checked"], 0)
        self.assertEqual(stats2["proposed"], 0)

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", return_value=(True, 204))
    def test_ytcheck_telegram_command_dispatches_workflow(self, mock_disp, mock_tg):
        client = wh.app.test_client()
        resp = client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/ytcheck"}})
        self.assertEqual(resp.status_code, 200)
        mock_disp.assert_called_once()
        self.assertEqual(mock_disp.call_args.args[2], "yt_launch_express_check.yml")
        self.assertIn("Check Express YouTube", mock_tg.call_args.args[1]["text"])


if __name__ == "__main__":
    unittest.main()
