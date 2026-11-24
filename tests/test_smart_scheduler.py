from datetime import datetime, timezone
import unittest
from unittest.mock import MagicMock

import smart_scheduler as ss


class TestSmartScheduler(unittest.TestCase):
    def test_compute_best_schedule_picks_future_peak_slot(self):
        # Martedi 10:00 UTC (11:00 CET) -> prossimo picco spim YouTube deve essere 18:00 CET (17:00 UTC)
        now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
        iso_utc, label = ss.compute_best_schedule("youtube", artist="spim ai project", market="Italian", now_utc=now)
        self.assertEqual(iso_utc, "2026-11-24T17:00:00Z")
        self.assertIn("18:00", label)

    def test_threads_respects_youtube_not_before(self):
        now = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)
        yt_pub = datetime(2026, 11, 24, 17, 0, tzinfo=timezone.utc)  # 18:00 CET
        iso_utc, _ = ss.compute_best_schedule(
            "threads", artist="spim ai project", market="Italian", now_utc=now, not_before_utc=yt_pub
        )
        # Deve essere almeno dopo le 18:00 CET -> slot 18:15 CET (17:15 UTC)
        self.assertEqual(iso_utc, "2026-11-24T17:15:00Z")

    def test_detect_best_youtube_hour_from_channel_history(self):
        mock_yt = MagicMock()
        mock_yt.channels().list().execute.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU123"}}}]
        }
        mock_yt.playlistItems().list().execute.return_value = {
            "items": [{"contentDetails": {"videoId": f"v{i}"}} for i in range(6)]
        }
        # 3 video pubblicati alle 20:00 CET con molte views vs 3 alle 12:00 CET con poche views
        mock_yt.videos().list().execute.return_value = {
            "items": [
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-01T19:00:00Z"}, "statistics": {"viewCount": "5000"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-02T19:00:00Z"}, "statistics": {"viewCount": "6000"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-03T19:00:00Z"}, "statistics": {"viewCount": "5500"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-01T11:00:00Z"}, "statistics": {"viewCount": "100"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-02T11:00:00Z"}, "statistics": {"viewCount": "120"}},
                {"status": {"privacyStatus": "public"}, "snippet": {"publishedAt": "2026-11-03T11:00:00Z"}, "statistics": {"viewCount": "90"}},
            ]
        }
        best = ss.detect_best_youtube_hour(mock_yt, ss.resolve_timezone("Italian"))
        self.assertEqual(best, 20)


if __name__ == "__main__":
    unittest.main()
