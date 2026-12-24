import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ["TELEGRAM_TOKEN"] = "123456:TESTTOKEN"
os.environ["GITHUB_TOKEN"] = "ghp_test"
os.environ["ALLOWED_USER_ID"] = "42"

import scheduled_posts_apply as spa
import scheduled_posts_audit as saud
from api import command_usage as cu
from api import webhook as wh
from youtube.audit_scoring import parse_iso_duration_seconds as shared_parse_iso_duration_seconds


class TestScheduledPostsCommand(unittest.TestCase):
    def setUp(self):
        cu.clear_usage_cache()
        self.client = wh.app.test_client()

    def test_compute_reschedule_proposals_detects_24h_conflict_and_proposes_free_slot(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        items = [
            {
                "platform": "instagram",
                "channel": "channel_b",
                "artist": "Channel B",
                "target_id": "buf_1",
                "buffer_channel_id": "ch_ig",
                "title": "Post 1",
                "url": "",
                "current_at": "2026-12-03T18:00:00Z",
                "best_hour": None,
                "best_weekdays": None,
            },
            {
                "platform": "instagram",
                "channel": "channel_b",
                "artist": "Channel B",
                "target_id": "buf_2",
                "buffer_channel_id": "ch_ig",
                "title": "Post 2 ravvicinato",
                "url": "",
                "current_at": "2026-12-04T08:00:00Z",
                "best_hour": None,
                "best_weekdays": None,
            },
        ]
        props = saud.compute_reschedule_proposals(items, now_utc=now, market="Italian", min_gap_hours=24.0)
        self.assertEqual(len(props), 2)
        self.assertTrue(props[0]["has_gap_conflict"])
        self.assertTrue(props[1]["has_gap_conflict"])

        for p in props:
            self.assertNotEqual(p["proposed_at"], p["current_at"])
            card_txt, kb = saud.build_item_card(p)
            self.assertIn("Attuale:", card_txt)
            self.assertIn("Proposta:", card_txt)
            self.assertEqual(kb["inline_keyboard"][0][0]["callback_data"], f"sched_move:{p['id']}")
            self.assertIn("Riprogramma", kb["inline_keyboard"][0][0]["text"])
            self.assertEqual(kb["inline_keyboard"][1][0]["callback_data"], f"sched_ok:{p['id']}")
            self.assertEqual(kb["inline_keyboard"][1][0]["text"], "✅ OK")

    @patch("scheduled_posts_apply.send_telegram_resilient")
    @patch("scheduled_posts_apply.nb.buffer_graphql")
    def test_apply_reschedule_updates_buffer_post(self, mock_gql, mock_tg):
        mock_gql.return_value = {"editPost": {"post": {"id": "buf_1", "dueAt": "2026-12-06T18:00:00Z"}}}
        with tempfile.TemporaryDirectory() as td:
            qfile = Path(td) / "queue.json"
            qfile.write_text(json.dumps([{
                "id": "sp_1_01",
                "status": "pending",
                "platform": "tiktok",
                "channel": "channel_a",
                "artist": "Channel A",
                "target_id": "buf_1",
                "title": "Clip TikTok",
                "current_at": "2026-12-03T18:00:00Z",
                "current_label": "Gio 03/12 19:00 CET",
                "proposed_at": "2026-12-06T18:00:00Z",
                "proposed_label": "Dom 06/12 19:00 CET",
            }]), encoding="utf-8")
            with patch.dict("os.environ", {"BUFFER_API_TOKEN": "tok-channel_a"}):
                res = spa.apply_reschedule("sp_1_01", queue_file=str(qfile))
            self.assertTrue(res["ok"])
            saved = json.loads(qfile.read_text(encoding="utf-8"))
            self.assertEqual(saved[0]["status"], "rescheduled")
            self.assertEqual(saved[0]["current_at"], "2026-12-06T18:00:00Z")
            mock_tg.assert_called_once()

    @patch("scheduled_posts_apply.send_telegram_resilient")
    @patch("scheduled_posts_apply.yac.get_youtube_service")
    def test_apply_reschedule_updates_youtube_private_video(self, mock_yt_svc, mock_tg):
        fake_yt = MagicMock()
        fake_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "yt_abc",
                "status": {
                    "privacyStatus": "private",
                    "publishAt": "2026-12-03T18:00:00Z",
                    "selfDeclaredMadeForKids": False,
                    "embeddable": True,
                    "containsSyntheticMedia": True,
                },
            }]
        }
        mock_yt_svc.return_value = fake_yt

        with tempfile.TemporaryDirectory() as td:
            qfile = Path(td) / "queue.json"
            qfile.write_text(json.dumps([{
                "id": "sp_2_01",
                "status": "pending",
                "platform": "youtube",
                "channel": "channel_b",
                "artist": "Channel B",
                "target_id": "yt_abc",
                "title": "Track Phonk",
                "current_at": "2026-12-03T18:00:00Z",
                "current_label": "Gio 03/12 19:00 CET",
                "proposed_at": "2026-12-07T18:00:00Z",
                "proposed_label": "Lun 07/12 19:00 CET",
            }]), encoding="utf-8")
            res = spa.apply_reschedule("sp_2_01", queue_file=str(qfile))

        self.assertTrue(res["ok"])
        upd_kwargs = fake_yt.videos().update.call_args.kwargs
        self.assertEqual(upd_kwargs["body"]["status"]["publishAt"], "2026-12-07T18:00:00Z")
        self.assertTrue(upd_kwargs["body"]["status"]["containsSyntheticMedia"])
        mock_tg.assert_called_once()

    @patch("api.extra_commands.requests.post")
    @patch("api.webhook.tg_post")
    def test_scheduled_command_dispatches_audit_workflow(self, mock_tg, mock_post):
        mock_post.return_value = MagicMock(status_code=204)
        resp = self.client.post(
            "/api/webhook",
            json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/scheduled"}},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("scheduled_posts_audit.yml/dispatches", mock_post.call_args.args[0])
        self.assertIn("Verifica post programmati avviata", mock_tg.call_args.args[1]["text"])

    @patch("api.scheduled_callbacks.requests.post")
    @patch("api.webhook.tg_post")
    def test_sched_ok_does_nothing_and_does_not_dispatch(self, mock_tg, mock_post):
        update = {
            "callback_query": {
                "id": "cb_ok",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 77},
                "data": "sched_ok:sp_1_01",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_not_called()
        methods = [c.args[0] for c in mock_tg.call_args_list]
        self.assertIn("answerCallbackQuery", methods)
        self.assertIn("editMessageReplyMarkup", methods)

    @patch("api.scheduled_callbacks.requests.post")
    @patch("api.webhook.tg_post")
    def test_sched_move_dispatches_reschedule_workflow(self, mock_tg, mock_post):
        mock_post.return_value = MagicMock(status_code=204)
        update = {
            "callback_query": {
                "id": "cb_mv",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 78},
                "data": "sched_move:sp_1_01",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("apply_scheduled_reschedule.yml/dispatches", mock_post.call_args.args[0])
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"], {"item_id": "sp_1_01"})


class TestScheduledAuditIsoDuration(unittest.TestCase):
    def test_uses_shared_parser_with_days_and_optional_components(self):
        self.assertIs(saud.parse_iso_duration_seconds, shared_parse_iso_duration_seconds)
        self.assertEqual(saud.parse_iso_duration_seconds("P1DT2H3M4S"), 93784)
        self.assertEqual(saud.parse_iso_duration_seconds("PT45S"), 45)
        self.assertEqual(saud.parse_iso_duration_seconds("P1D"), 86400)
        self.assertEqual(saud.parse_iso_duration_seconds("nope"), 0)
        self.assertEqual(saud.parse_iso_duration_seconds(""), 0)

    def test_local_parser_and_regex_were_removed(self):
        self.assertFalse(hasattr(saud, "_parse_iso_duration_seconds"))
        self.assertFalse(hasattr(saud, "_ISO_DUR_RE"))


if __name__ == "__main__":
    unittest.main()
