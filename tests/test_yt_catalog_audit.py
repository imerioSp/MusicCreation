import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import yt_catalog_audit as yca


class TestYtCatalogAudit(unittest.TestCase):
    def test_parse_iso_duration_seconds(self):
        self.assertEqual(yca.parse_iso_duration_seconds("PT45S"), 45)
        self.assertEqual(yca.parse_iso_duration_seconds("PT3M12S"), 192)
        self.assertEqual(yca.parse_iso_duration_seconds("PT1H2M5S"), 3725)
        self.assertEqual(yca.parse_iso_duration_seconds(""), 0)

    def test_opportunity_score_prioritizes_unoptimized_public_videos(self):
        private_vid = {
            "privacy_status": "private",
            "tags": [],
            "description": "",
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "title": "Short",
            "views": 500,
            "is_short": False,
        }
        weak_vid = dict(private_vid, privacy_status="public")
        strong_vid = {
            "privacy_status": "public",
            "tags": ["a", "b", "c", "d", "e", "f"],
            "description": "Descrizione lunga " * 15 + "#phonk #music",
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "title": "Titolo SEO Ottimizzato Perfetto | Brazilian Phonk",
            "views": 80000,
            "is_short": True,
        }

        self.assertEqual(yca.opportunity_score(private_vid), -1)
        self.assertGreater(yca.opportunity_score(weak_vid), yca.opportunity_score(strong_vid))

    def test_sanitize_rules_guardrails(self):
        rules = ["  regola   1  ", "x" * 250, "", "regola 3", "regola 4"]
        cleaned = yca.sanitize_rules(rules, max_items=3, max_len=160)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0], "regola 1")
        self.assertEqual(len(cleaned[1]), 160)

    def test_evaluate_and_self_optimize_triggers_rollback(self):
        old_date = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        history = [
            {"video_id": "v1", "prompt_version": 1, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 25.0},
            {"video_id": "v2", "prompt_version": 1, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 20.0},
            {"video_id": "v3", "prompt_version": 1, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": 30.0},
            {"video_id": "v4", "prompt_version": 2, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": -15.0},
            {"video_id": "v5", "prompt_version": 2, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": True, "delta_vpd_pct": -10.0},
            {"video_id": "v6", "prompt_version": 2, "applied_at": old_date, "views_per_day_before": 10.0, "evaluated": False},
        ]
        catalog_by_id = {"v6": {"video_id": "v6", "views": 100, "views_per_day": 8.0}}
        prompts_cfg = {
            "version": 2,
            "previous_snapshot": {
                "version": 1,
                "guidelines": {"itphonk": ["regola v1"], "spim": ["regola v1"], "thumbnails": ["thumb v1"]},
            },
            "guidelines": {"itphonk": ["regola v2"], "spim": ["regola v2"], "thumbnails": ["thumb v2"]},
        }

        msg = yca.evaluate_and_self_optimize(catalog_by_id, history, [], prompts_cfg)
        self.assertIsNotNone(msg)
        self.assertIn("Rollback", msg)
        self.assertTrue(history[-1]["evaluated"])
        self.assertEqual(prompts_cfg["version"], 3)
        self.assertEqual(prompts_cfg["guidelines"]["itphonk"], ["regola v1"])

    @patch.object(yca.client.models, "generate_content")
    def test_generate_proposal_forces_no_thumbnail_for_shorts(self, mock_gen):
        fake_json = json.dumps({
            "rationale": "Migliora CTR",
            "new_title": "Test Short #Shorts",
            "new_description": "Descrizione #Shorts #phonk",
            "new_tags": ["phonk", "shorts"],
            "new_hashtags": ["Shorts", "phonk"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "suggest_new_thumbnail": True,
            "thumbnail_prompt": "Neon car drift",
        })
        mock_resp = MagicMock()
        mock_resp.text = fake_json
        mock_gen.return_value = mock_resp

        short_video = {
            "channel": "itphonk",
            "video_id": "abc123",
            "is_short": True,
            "title": "Old Short",
            "description": "Old desc",
            "tags": [],
            "category_id": "22",
            "default_language": None,
            "default_audio_language": None,
            "views": 300,
            "views_per_day": 15.0,
            "likes": 20,
            "engagement_rate": 0.06,
        }
        prompts_cfg = {"guidelines": {"itphonk": [], "thumbnails": []}}
        prop = yca.generate_proposal_for_video(short_video, prompts_cfg)

        self.assertFalse(prop.suggest_new_thumbnail)
        self.assertEqual(prop.thumbnail_prompt, "")

    @patch("yt_catalog_audit.tg_post")
    def test_send_proposal_card_escapes_html_and_builds_buttons(self, mock_tg):
        proposal = {
            "id": "b1_vid1",
            "channel": "spim",
            "video_id": "vid1",
            "preview_thumb_path": None,
            "current": {
                "is_short": True,
                "views": 1200,
                "views_per_day": 40.5,
                "title": "Old <Title> & Co",
            },
            "proposed": {
                "new_title": "New <SEO> & Title",
                "new_tags": ["tag1", "tag2"],
                "new_hashtags": ["spim", "music"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "rationale": "Aumenta CTR <3s>",
            },
        }
        yca.send_proposal_card(proposal)
        mock_tg.assert_called_once()
        method = mock_tg.call_args.args[0]
        payload = mock_tg.call_args.kwargs["payload"]
        self.assertEqual(method, "sendMessage")
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertIn("New &lt;SEO&gt; &amp; Title", payload["text"])
        self.assertIn("Old &lt;Title&gt; &amp; Co", payload["text"])
        callbacks = [
            btn["callback_data"]
            for row in payload["reply_markup"]["inline_keyboard"]
            for btn in row
        ]
        self.assertIn("ytaudit_all:b1_vid1", callbacks)
        self.assertIn("ytaudit_meta:b1_vid1", callbacks)
        self.assertIn("ytaudit_reject:b1_vid1", callbacks)
        self.assertNotIn("ytaudit_thumb:b1_vid1", callbacks)

    def test_yt_audit_prompts_json_integrity(self):
        data = yca.load_json(yca.PROMPTS_FILE, {})
        self.assertIn("guidelines", data)
        for key in ("itphonk", "spim", "thumbnails"):
            self.assertIn(key, data["guidelines"])
            self.assertTrue(len(data["guidelines"][key]) >= 1)


if __name__ == "__main__":
    unittest.main()
