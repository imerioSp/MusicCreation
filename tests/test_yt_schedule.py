import base64
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import smart_scheduler
import yt_schedule_audit as ysa
import yt_schedule_apply as ysap
from api import webhook as wh


class TestYtSchedule(unittest.TestCase):
    def test_plan_enforces_24h_gap_from_latest_public_and_between_all_privates(self):
        now_utc = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        latest_pub = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)  # pubblicato 2 ore fa

        privs = [
            # Gia programmato ma solo 10h dopo ultimo pubblico -> conflitto <24h!
            {
                "video_id": "v_conflict",
                "title": "Video Conflitto",
                "is_short": False,
                "uploaded_at": "2026-11-26T10:00:00Z",
                "publish_at": "2026-11-27T18:00:00Z",
                "default_language": "it",
                "default_audio_language": "it",
            },
            # Gia programmato correttamente (oltre 48h dopo ultimo pubblico) -> mantenuto
            {
                "video_id": "v_good",
                "title": "Video OK",
                "is_short": False,
                "uploaded_at": "2026-11-26T12:00:00Z",
                "publish_at": "2026-11-29T18:00:00Z",
                "default_language": "it",
                "default_audio_language": "it",
            },
            # Non programmato 1
            {
                "video_id": "v_unsched_1",
                "title": "Privato Uno",
                "is_short": False,
                "uploaded_at": "2026-11-25T10:00:00Z",
                "publish_at": "",
                "default_language": "it",
                "default_audio_language": "it",
            },
            # Non programmato 2 (Short)
            {
                "video_id": "v_unsched_2",
                "title": "Privato Short #Shorts",
                "is_short": True,
                "uploaded_at": "2026-11-26T14:00:00Z",
                "publish_at": "",
                "default_language": "it",
                "default_audio_language": "it",
            },
        ]

        plan = ysa.plan_channel_private_schedule(
            "itphonk",
            privs,
            latest_public_dt=latest_pub,
            now_utc=now_utc,
            min_gap_hours=24.0,
        )

        self.assertEqual(len(plan["kept_items"]), 1)
        self.assertEqual(plan["kept_items"][0]["video_id"], "v_good")
        self.assertEqual(len(plan["items"]), 3)

        by_fmt: dict[str, list] = {"youtube": [latest_pub], "youtube_short": []}
        short_ids = {p["video_id"] for p in privs if p.get("is_short")}
        for k in plan["kept_items"]:
            fk = "youtube_short" if k["video_id"] in short_ids else "youtube"
            by_fmt[fk].append(smart_scheduler.parse_utc_iso(k["publish_at"]))
        for it in plan["items"]:
            fk = "youtube_short" if it.get("is_short") else "youtube"
            by_fmt[fk].append(smart_scheduler.parse_utc_iso(it["proposed_publish_at"]))

        for fk, times in by_fmt.items():
            ordered = sorted(t for t in times if t is not None)
            for a, b in zip(ordered, ordered[1:]):
                gap_h = (b - a).total_seconds() / 3600.0
                self.assertGreaterEqual(
                    gap_h,
                    24.0,
                    f"Gap < 24h rilevato su formato {fk} tra {a} e {b}: {gap_h:.2f}h",
                )

    @patch("yt_schedule_apply.yac.get_youtube_service")
    def test_apply_schedule_updates_private_and_skips_public(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.side_effect = [
            {"items": [{"status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "embeddable": True, "containsSyntheticMedia": True}}]},
            {"items": [{"status": {"privacyStatus": "public"}}]},
        ]
        mock_get_yt.return_value = mock_yt

        res = ysap.apply_schedule_proposal({
            "channel": "spim",
            "items": [
                {"video_id": "v1", "title": "Track 1", "proposed_publish_at": "2026-11-28T17:00:00Z", "proposed_label": "Sab 28/11 18:00 CET"},
                {"video_id": "v2", "title": "Track 2", "proposed_publish_at": "2026-11-29T17:00:00Z", "proposed_label": "Dom 29/11 18:00 CET"},
            ],
        })
        self.assertEqual(len(res["scheduled"]), 1)
        self.assertEqual(len(res["skipped"]), 1)
        self.assertEqual(res["errors"], [])
        mock_yt.videos().update.assert_called_once()
        upd_body = mock_yt.videos().update.call_args.kwargs["body"]
        self.assertEqual(upd_body["status"]["publishAt"], "2026-11-28T17:00:00Z")
        self.assertTrue(upd_body["status"]["containsSyntheticMedia"])

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", return_value=(True, 204))
    def test_ytschedule_command_dispatches_workflow(self, mock_disp, mock_tg):
        client = wh.app.test_client()
        resp = client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/ytschedule"}})
        self.assertEqual(resp.status_code, 200)
        mock_disp.assert_called_once()
        self.assertIn("24 ore", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytsch_apply_callback_dispatches_apply_workflow(self, mock_get, mock_put, mock_post, mock_tg):
        proposals = [{"id": "sch_1_itphonk", "channel": "itphonk", "status": "pending", "items": []}]
        mock_get.return_value.json.return_value = {
            "sha": "sha_sch",
            "content": base64.b64encode(json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        client = wh.app.test_client()
        resp = client.post("/api/webhook", json={
            "callback_query": {
                "id": "cb_sch_1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 88},
                "data": "ytsch_apply:sch_1_itphonk",
            }
        })
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_called_once()
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"], {"proposal_id": "sch_1_itphonk"})


if __name__ == "__main__":
    unittest.main()
