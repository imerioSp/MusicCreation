import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import smart_release_launcher as srl
from api import webhook as wh


class TestSprint8LauncherAndABSwap(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    @patch("api.webhook.tg_post")
    @patch("api.webhook._http_post")
    def test_launch_all_callback_dispatches_smart_release_workflow(self, mock_post, mock_tg):
        mock_post.return_value = MagicMock(status_code=204)
        update = {
            "callback_query": {
                "id": "cb_launch_1",
                "from": {"id": 42},
                "message": {
                    "chat": {"id": 10},
                    "message_id": 77,
                    "reply_markup": {
                        "inline_keyboard": [
                            [{"text": "🔥 Top", "callback_data": "rate_top:idea_55"}],
                            [{"text": "🚀 Approva & Schedula Tutto", "callback_data": "launch_all:idea_55"}],
                        ]
                    },
                },
                "data": "launch_all:idea_55",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("smart_release_launch.yml/dispatches", mock_post.call_args.args[0])
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"]["target_id"], "idea_55")
        methods = [c.args[0] for c in mock_tg.call_args_list]
        self.assertIn("answerCallbackQuery", methods)
        self.assertIn("sendMessage", methods)

    @patch("smart_release_launcher.send_telegram_resilient")
    @patch("smart_release_launcher.nb.create_buffer_post", return_value={"post": {"id": "buf_ok"}})
    @patch("smart_release_launcher.nb.find_confident_instagram_audio", return_value=None)
    @patch("smart_release_launcher.nb.drive_direct_url", return_value="https://drive.google.com/uc?export=download&id=F1")
    @patch("smart_release_launcher.nb.get_drive_files", return_value=[
        {"Name": "tiki_short_18s_9x16.mp4", "ID": "V1"},
        {"Name": "tiki_cover.jpg", "ID": "C1"},
    ])
    @patch("smart_release_launcher.nb.get_buffer_channels", return_value=[
        {"id": "ch_ig", "service": "instagram", "organizationId": "org1"},
        {"id": "ch_tt", "service": "tiktok", "organizationId": "org1"},
        {"id": "ch_th", "service": "threads", "organizationId": "org1"},
    ])
    @patch("smart_release_launcher.yac.get_youtube_service")
    def test_smart_release_launcher_schedules_yt_and_buffer_idempotently(
        self, mock_yt_svc, _mock_ch, _mock_files, _mock_url, _mock_aud, mock_buf_create, mock_tg
    ):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {"items": []}
        mock_yt.videos().list().execute.return_value = {
            "items": [{"status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "embeddable": True}}]
        }
        mock_yt_svc.return_value = mock_yt

        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "history.json"
            hfile.write_text(json.dumps([{
                "id": "idea_55",
                "title": "Tiki Taka Funk",
                "slug": "tiki_taka_funk",
                "channel": "Channel B",
                "market": "Italian",
                "drive_folder": "2026-12-03_2000_tiki_taka_funk",
                "youtube_video_ids": ["vid_16x9", "vid_short"],
            }]), encoding="utf-8")

            now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
            with patch.dict(os.environ, {"BUFFER_API_TOKEN_CHANNEL_B": "tok_itp"}, clear=False):
                res = srl.launch_smart_release("idea_55", history_path=str(hfile), now_utc=now)

            self.assertTrue(res["ok"])
            self.assertFalse(res["already_launched"])
            self.assertEqual(mock_yt.videos().update.call_count, 2)
            self.assertEqual(mock_buf_create.call_count, 3)  # IG + TikTok + Threads
            mock_tg.assert_called_once()

            # Seconda chiamata idempotente: non riprogramma nulla
            res2 = srl.launch_smart_release("idea_55", history_path=str(hfile), now_utc=now)
            self.assertTrue(res2["already_launched"])
            self.assertEqual(mock_buf_create.call_count, 3)

    def test_ab_title_swap_uses_variant_2_at_zero_ai_tokens_on_48h_underperformer(self):
        try:
            import yt_launch_express_check as yle
        except ImportError:
            self.skipTest("google-genai non installato in locale")

        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        pub_48h = (now - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
        pub_old = (now - timedelta(hours=1200)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def _vid(vid, pub, views, title):
            return {
                "channel": "channel_b",
                "video_id": vid,
                "title": title,
                "description": "Descrizione #phonk #channel_b",
                "tags": ["phonk", "channel_b"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "published_at": pub,
                "privacy_status": "public",
                "duration_s": 140,
                "is_short": False,
                "views": views,
                "likes": 2,
                "comments": 0,
                "views_per_day": round(views / (2.0 if pub == pub_48h else 50.0), 2),
                "engagement_rate": 0.02,
            }

        catalog = [
            _vid("b1", pub_old, 2500, "Base 1"),
            _vid("b2", pub_old, 2400, "Base 2"),
            _vid("b3", pub_old, 2600, "Base 3"),
            _vid("vid_ab_1", pub_48h, 10, "Titolo Uno Originale"),
        ]
        history = [{
            "id": "h_ab_1",
            "youtube_video_ids": ["vid_ab_1"],
            "youtube_titles": [
                "Titolo Uno Originale",
                "TITOLO DUE PUNCHLINE 🔥 | Channel B",
                "Titolo Tre SEO Brazilian Phonk",
            ],
        }]
        proposals = []
        checks = {}

        with patch("yt_launch_express_check._call_generate_proposal") as mock_llm, \
             patch("yt_launch_express_check._call_generate_thumbnail") as mock_thumb, \
             patch("yt_launch_express_check.yca.send_proposal_card") as mock_card:
            stats = yle.run_express_checks(
                catalog, proposals, checks, {"version": 1, "guidelines": {}},
                now_utc=now, history_items=history,
            )

        self.assertEqual(stats["proposed"], 1)
        self.assertEqual(stats["ab_swaps_zero_token"], 1)
        mock_llm.assert_not_called()
        mock_thumb.assert_not_called()
        mock_card.assert_called_once()
        self.assertEqual(proposals[0]["proposed"]["new_title"], "TITOLO DUE PUNCHLINE 🔥 | Channel B")
        self.assertTrue(proposals[0]["ab_title_swap"]["zero_token"])


class TestSmartReleaseOutcomeRetry(unittest.TestCase):
    @patch("smart_release_launcher.send_telegram_resilient")
    @patch("smart_release_launcher.yac.get_youtube_service", return_value=None)
    @patch("smart_release_launcher._schedule_buffer_channels")
    @patch("smart_release_launcher._schedule_youtube_videos")
    def test_failed_launch_is_not_marked_and_can_retry(self, mock_yt, mock_buf, _mock_svc, _mock_tg):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "history.json"
            hfile.write_text(json.dumps([{"id": "idea_fail", "title": "Fail", "channel": "Channel B"}]), encoding="utf-8")
            now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

            mock_yt.return_value = [srl._outcome(False, "YT errore")]
            mock_buf.return_value = [srl._outcome(False, "Buffer errore")]
            res = srl.launch_smart_release("idea_fail", history_path=str(hfile), now_utc=now)
            self.assertFalse(res["ok"])
            saved = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertNotIn("release_launched_at", saved[0])

            mock_yt.return_value = [srl._outcome(True, "YT ok")]
            mock_buf.return_value = [srl._outcome(True, "Buffer ok")]
            res2 = srl.launch_smart_release("idea_fail", history_path=str(hfile), now_utc=now)
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["already_launched"])
            saved2 = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertIn("release_launched_at", saved2[0])


if __name__ == "__main__":
    unittest.main()
