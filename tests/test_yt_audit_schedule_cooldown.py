import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import smart_scheduler as ss
import yt_catalog_apply as ycap
import yt_catalog_audit as yca


class TestYtAuditScheduleAndCooldown(unittest.TestCase):
    def test_proposal_cooldown_blocks_videos_proposed_within_7_days(self):
        now = datetime.now(timezone.utc)
        proposals = [
            {"video_id": "v_rejected_2d", "status": "rejected", "created_at": (now - timedelta(days=2)).isoformat()},
            {"video_id": "v_ignored_6d", "status": "ignored", "created_at": (now - timedelta(days=6)).isoformat()},
            {"video_id": "v_pending_20d", "status": "pending", "created_at": (now - timedelta(days=20)).isoformat()},
            {"video_id": "v_old_rejected_9d", "status": "rejected", "created_at": (now - timedelta(days=9)).isoformat()},
            {"video_id": "channel_spim", "kind": "channel_meta", "status": "pending", "created_at": now.isoformat()},
        ]
        blocked = yca.get_recently_proposed_video_ids(proposals, cooldown_days=7)
        self.assertIn("v_rejected_2d", blocked)
        self.assertIn("v_ignored_6d", blocked)
        self.assertIn("v_pending_20d", blocked)
        self.assertNotIn("v_old_rejected_9d", blocked)
        self.assertNotIn("channel_spim", blocked)

    def test_private_videos_proposed_schedule_enforces_24h_gap(self):
        now = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)
        existing_slot = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)  # Ven 19:00 CET
        booked = [existing_slot]

        v1 = {"video_id": "priv1", "privacy_status": "private", "publish_at": "", "is_short": False, "default_language": "it"}
        v2 = {"video_id": "priv2", "privacy_status": "private", "publish_at": "", "is_short": False, "default_language": "it"}
        v_pub = {"video_id": "pub1", "privacy_status": "public", "publish_at": "", "is_short": False}

        utc1, lbl1 = yca.propose_schedule_for_private_video(v1, "itphonk", booked, now_utc=now, min_gap_hours=24.0)
        utc2, lbl2 = yca.propose_schedule_for_private_video(v2, "itphonk", booked, now_utc=now, min_gap_hours=24.0)
        utc_pub, _ = yca.propose_schedule_for_private_video(v_pub, "itphonk", booked, now_utc=now, min_gap_hours=24.0)

        self.assertIsNotNone(utc1)
        self.assertIsNotNone(utc2)
        self.assertIsNone(utc_pub)

        dt1 = ss.parse_utc_iso(utc1)
        dt2 = ss.parse_utc_iso(utc2)
        self.assertGreaterEqual(abs((dt1 - existing_slot).total_seconds()), 24 * 3600)
        self.assertGreaterEqual(abs((dt2 - existing_slot).total_seconds()), 24 * 3600)
        self.assertGreaterEqual(abs((dt2 - dt1).total_seconds()), 24 * 3600)

        # Verifica resa schematica nella scheda Telegram
        card = yca.build_proposal_html({
            "id": "b1_priv1",
            "channel": "itphonk",
            "video_id": "priv1",
            "current": {**v1, "title": "Old", "views": 0, "views_per_day": 0.0},
            "proposed": {
                "new_title": "New Private Track",
                "new_description": "Desc #phonk #itphonk #music",
                "new_tags": ["phonk"],
                "new_hashtags": ["phonk"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "publish_at": utc1,
                "publish_label": lbl1,
                "rationale": "Video privato pronto -> programmato a >=24h.",
            },
        }, is_photo=False)
        self.assertIn("🔒 Privato → 📅 Programmato", card)

    @patch("yt_catalog_apply.get_youtube_service")
    @patch("yt_catalog_apply.smart_scheduler.analyze_youtube_channel_schedule")
    def test_apply_single_transitions_private_to_scheduled_with_24h_check(self, mock_sched, mock_get_yt):
        mock_yt = MagicMock()
        mock_get_yt.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "snippet": {"title": "Old Private", "description": "Old desc", "categoryId": "10"},
                "status": {"privacyStatus": "private"},
            }]
        }
        # Uno slot gia occupato in conflitto (<24h) con lo slot proposto: deve ricalcolarne uno valido >=24h
        proposed_dt = datetime.now(timezone.utc) + timedelta(days=2)
        conflicting_dt = proposed_dt + timedelta(hours=3)
        mock_sched.return_value = {"best_hour": 19, "best_weekdays": [4, 5], "booked_datetimes": [conflicting_dt]}

        proposal = {
            "id": "b1_priv_apply",
            "channel": "itphonk",
            "video_id": "vid_priv_1",
            "current": {"is_short": False, "duration_s": 120, "privacy_status": "private"},
            "proposed": {
                "new_title": "New Scheduled Track",
                "new_description": "Desc #phonk #itphonk #music",
                "new_tags": ["phonk"],
                "category_id": "10",
                "default_language": "it",
                "default_audio_language": "it",
                "publish_at": proposed_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "publish_label": "Vecchio Slot",
                "change_privacy_to_scheduled": True,
            },
        }
        parts = ycap.apply_single(proposal, "meta")
        self.assertTrue(any(p.startswith("Programmato(") for p in parts))

        update_body = mock_yt.videos().update.call_args.kwargs["body"]
        self.assertEqual(update_body["status"]["privacyStatus"], "private")
        applied_dt = ss.parse_utc_iso(update_body["status"]["publishAt"])
        self.assertIsNotNone(applied_dt)
        self.assertGreaterEqual(abs((applied_dt - conflicting_dt).total_seconds()), 24 * 3600)


if __name__ == "__main__":
    unittest.main()
