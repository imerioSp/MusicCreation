import unittest
from datetime import datetime, timedelta, timezone

import scheduled_posts_audit as spa
import yt_schedule_audit as ysa


class TestYt24hGapPerFormat(unittest.TestCase):
    def test_video_and_short_can_be_within_24h_while_same_format_requires_24h(self):
        now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
        latest_pub = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)  # 16:9 pubblicato 2h fa
        privs = [
            {
                "video_id": "v_long_1",
                "title": "Video 16:9 Uno",
                "is_short": False,
                "uploaded_at": "2026-12-03T10:00:00Z",
                "publish_at": "",
                "default_language": "it",
                "default_audio_language": "it",
            },
            {
                "video_id": "v_short_1",
                "title": "Short Uno #Shorts",
                "is_short": True,
                "uploaded_at": "2026-12-03T11:00:00Z",
                "publish_at": "",
                "default_language": "it",
                "default_audio_language": "it",
            },
            {
                "video_id": "v_short_2",
                "title": "Short Due #Shorts",
                "is_short": True,
                "uploaded_at": "2026-12-03T12:00:00Z",
                "publish_at": "",
                "default_language": "it",
                "default_audio_language": "it",
            },
        ]
        plan = ysa.plan_channel_private_schedule(
            "itphonk",
            privs,
            latest_public_dt=latest_pub,
            now_utc=now,
            min_gap_hours=24.0,
        )
        by_id = {it["video_id"]: datetime.fromisoformat(it["proposed_publish_at"].replace("Z", "+00:00")) for it in plan["items"]}
        self.assertGreaterEqual((by_id["v_long_1"] - latest_pub).total_seconds(), 24 * 3600)
        self.assertGreaterEqual((by_id["v_short_2"] - by_id["v_short_1"]).total_seconds(), 24 * 3600)
        # Tra lo Short e il video 16:9 non è richiesto il blocco delle 24h
        self.assertLess(abs((by_id["v_short_1"] - by_id["v_long_1"]).total_seconds()), 24 * 3600)

    def test_reschedule_groups_youtube_and_youtube_short_independently(self):
        self.assertEqual(
            spa._group_key({"channel": "itphonk", "platform": "youtube"}),
            ("itphonk", "youtube"),
        )
        self.assertEqual(
            spa._group_key({"channel": "itphonk", "platform": "youtube_short"}),
            ("itphonk", "youtube_short"),
        )


if __name__ == "__main__":
    unittest.main()
