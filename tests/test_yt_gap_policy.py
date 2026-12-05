import unittest
from datetime import datetime, timedelta, timezone

import smart_scheduler


class TestYouTubeGapPolicy(unittest.TestCase):
    def test_shared_constants(self):
        self.assertEqual(smart_scheduler.YT_MIN_GAP_HOURS, 6.0)
        self.assertEqual(smart_scheduler.YT_MAX_PER_DAY, 3)

    def test_gap_6h_blocks_conflict(self):
        tz = smart_scheduler.resolve_timezone("Italian")
        base = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
        booked = [base]
        # +5h -> conflitto
        self.assertTrue(smart_scheduler.has_schedule_conflict(base + timedelta(hours=5), booked, min_gap_hours=6, tz=tz, max_per_day=3))
        # +6h -> ok
        self.assertFalse(smart_scheduler.has_schedule_conflict(base + timedelta(hours=6), booked, min_gap_hours=6, tz=tz, max_per_day=3))

    def test_max_3_per_day_blocks_fourth(self):
        tz = smart_scheduler.resolve_timezone("Italian")
        # 3 slot nello stesso giorno locale (CET), gap 6h rispettato
        booked = [
            datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc),   # 01:00 CET
            datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc),   # 07:00 CET
            datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),  # 13:00 CET
        ]
        candidate_same_day = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)  # 19:00 CET, gap ok ma 4? del giorno
        self.assertTrue(smart_scheduler.has_schedule_conflict(candidate_same_day, booked, min_gap_hours=6, tz=tz, max_per_day=3))
        # giorno dopo ok
        next_day = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(smart_scheduler.has_schedule_conflict(next_day, booked, min_gap_hours=6, tz=tz, max_per_day=3))

    def test_compute_best_schedule_respects_6h_and_daily_cap(self):
        tz = smart_scheduler.resolve_timezone("Italian")
        now = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
        # 3 slot gi? occupati nello stesso giorno locale (ore distanziate 6h)
        booked = [
            datetime(2026, 12, 10, 7, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 10, 19, 0, tzinfo=timezone.utc),
        ]
        iso, _ = smart_scheduler.compute_best_schedule(
            "youtube",
            artist="spim ai project",
            market="Italian",
            now_utc=now,
            booked_datetimes_utc=booked,
            min_gap_hours=smart_scheduler.YT_MIN_GAP_HOURS,
            search_days=10,
        )
        chosen = smart_scheduler.parse_utc_iso(iso)
        self.assertIsNotNone(chosen)
        # non deve cadere nello stesso giorno locale dei 3 gi? presenti
        booked_day = booked[0].astimezone(tz).date()
        self.assertNotEqual(chosen.astimezone(tz).date(), booked_day)
        # e deve rispettare il gap
        for b in booked:
            self.assertGreaterEqual(abs((chosen - b).total_seconds()), 6 * 3600)


if __name__ == "__main__":
    unittest.main()
