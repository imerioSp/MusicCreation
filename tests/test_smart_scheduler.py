from datetime import datetime, timezone
import unittest
from unittest.mock import MagicMock

import smart_scheduler as ss


class TestSmartScheduler(unittest.TestCase):
    def test_prefers_better_weekday_when_close(self):
        # Lunedi 23/11 10:00 UTC -> per TikTok spim Lunedi non e top day, Martedi (24/11) e #1 -> sceglie Martedi 18:30 CET
        now = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
        iso_utc, label = ss.compute_best_schedule("tiktok", artist="spim ai project", market="Italian", now_utc=now)
        self.assertEqual(iso_utc, "2026-11-24T17:30:00Z")
        self.assertTrue(label.startswith("Mar 24/11 18:30"))

    def test_skips_booked_backlog_days_on_instagram(self):
        # Mercoledi 25/11 10:00 UTC, ma Mercoledi e Giovedi sono gia nel backlog -> salta a Venerdi 27/11 18:00 CET
        now = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
        backlog = [
            datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 26, 17, 0, tzinfo=timezone.utc),
        ]
        iso_utc, label = ss.compute_best_schedule(
            "instagram", artist="spim ai project", market="Italian", now_utc=now, booked_datetimes_utc=backlog
        )
        self.assertEqual(iso_utc, "2026-11-27T17:00:00Z")
        self.assertTrue(label.startswith("Ven 27/11 18:00"))

    def test_analyze_youtube_detects_hour_weekday_and_backlog(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU123"}}}]
        }
        mock_yt.playlistItems().list().execute.return_value = {
            "items": [{"contentDetails": {"videoId": f"v{i}"}} for i in range(7)]
        }
        # 3 video pubblici di Venerdi alle 20:00 CET (alte views), 3 di Lunedi alle 12:00 CET (basse), 1 programmato futuro
        mock_yt.videos().list().execute.return_value = {
            "items": [
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-06T19:00:00Z"}, "statistics": {"viewCount": "5000"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-13T19:00:00Z"}, "statistics": {"viewCount": "6000"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-20T19:00:00Z"}, "statistics": {"viewCount": "5500"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-02T11:00:00Z"}, "statistics": {"viewCount": "100"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-09T11:00:00Z"}, "statistics": {"viewCount": "120"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-16T11:00:00Z"}, "statistics": {"viewCount": "90"}},
                {"status": {"privacyStatus": "private", "publishAt": "2027-01-15T17:00:00Z"}, "snippet": {"publishedAt": "2026-11-24T10:00:00Z"}, "statistics": {"viewCount": "0"}},
            ]
        }
        info = ss.analyze_youtube_channel_schedule(mock_yt, ss.resolve_timezone("Italian"))
        self.assertEqual(info["best_hour"], 20)
        self.assertEqual(info["best_weekdays"][0], 4)  # Venerdi
        self.assertEqual(len(info["booked_datetimes"]), 1)


if __name__ == "__main__":
    unittest.main()
