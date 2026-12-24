import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch, MagicMock

import smart_scheduler as ss


class TestSmartScheduler(unittest.TestCase):
    def setUp(self):
        self._isolate_scheduler_profile()

    def _isolate_scheduler_profile(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        missing_profile = f"{tmp.name}/scheduler_profile.json"
        p = patch.object(ss, 'SCHEDULER_PROFILE_FILE', missing_profile)
        p.start()
        self.addCleanup(p.stop)
        ss.clear_profile_cache()
        self.addCleanup(ss.clear_profile_cache)

    def test_prefers_better_weekday_when_close(self):
        # Lunedi 23/11 10:00 UTC -> per TikTok channel_a Lunedi non e top day, Martedi (24/11) e #1 -> sceglie Martedi 18:30 CET
        now = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
        iso_utc, label = ss.compute_best_schedule("tiktok", artist="Channel A", market="Italian", now_utc=now)
        self.assertEqual(iso_utc, "2026-11-24T17:30:00Z")
        self.assertTrue(label.startswith("Mar 24/11 18:30"))

    def test_skips_booked_backlog_days_on_instagram(self):
        # Mercoledi 25/11 10:00 UTC, ma Mercoledi e Giovedi sono gia nel backlog -> salta a Venerdi 27/11
        now = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
        backlog = [
            datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 26, 17, 0, tzinfo=timezone.utc),
        ]
        iso_utc, label = ss.compute_best_schedule(
            "instagram", artist="Channel A", market="Italian", now_utc=now, booked_datetimes_utc=backlog
        )
        chosen = ss.parse_utc_iso(iso_utc)
        tz = ss.resolve_timezone("Italian")
        self.assertEqual(chosen.astimezone(tz).date().isoformat(), "2026-11-27")
        self.assertTrue(label.startswith("Ven 27/11"))
        # rispetta gap minimo dai booked
        for b in backlog:
            self.assertGreaterEqual(abs((chosen - b).total_seconds()), 6 * 3600)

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
        info = ss.analyze_youtube_channel_schedule(mock_yt, tz=ss.resolve_timezone("Italian"))
        self.assertEqual(info["best_hour"], 20)
        self.assertEqual(info["best_weekdays"][0], 4)  # Venerdi
        self.assertEqual(len(info["booked_datetimes"]), 1)

    def test_analyze_youtube_channel_schedule_requires_tz_keyword(self):
        # tz e keyword-only: passarlo posizionalmente deve fallire (evita il bug market=/tz)
        with self.assertRaises(TypeError):
            ss.analyze_youtube_channel_schedule(None, timezone.utc)
        # Con tz= funziona anche con servizio nullo
        info = ss.analyze_youtube_channel_schedule(None, tz=timezone.utc)
        self.assertEqual(info, {"best_hour": None, "best_weekdays": None, "booked_datetimes": []})



    def test_adapt_schedule_profile_learns_best_hours_and_weekdays(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            yt_props = tmp_p / "yt_audit_proposals.json"
            prof_p = tmp_p / "scheduler_profile.json"
            # 4 video su channel_b: i video di Sabato alle 21:00 CET hanno resa molto piu alta di Lunedi alle 11:00 CET
            yt_props.write_text(json.dumps([
                {"video_id": "v1", "channel": "channel_b", "current": {"published_at": "2026-11-07T20:00:00Z", "views_per_day": 500, "engagement_rate": 0.08, "is_short": False}},
                {"video_id": "v2", "channel": "channel_b", "current": {"published_at": "2026-11-14T20:00:00Z", "views_per_day": 600, "engagement_rate": 0.09, "is_short": False}},
                {"video_id": "v3", "channel": "channel_b", "current": {"published_at": "2026-11-02T10:00:00Z", "views_per_day": 20, "engagement_rate": 0.01, "is_short": False}},
                {"video_id": "v4", "channel": "channel_b", "current": {"published_at": "2026-11-09T10:00:00Z", "views_per_day": 25, "engagement_rate": 0.01, "is_short": False}},
            ]), encoding="utf-8")

            msg = ss.adapt_schedule_profile(
                history_path=str(tmp_p / "missing_hist.json"),
                yt_proposals_path=str(yt_props),
                social_proposals_path=str(tmp_p / "missing_soc.json"),
                profile_path=str(prof_p),
                now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc),
            )
            self.assertIn("v2", msg)
            data = json.loads(prof_p.read_text(encoding="utf-8"))
            yt_itp = data["profiles"]["youtube"]["channel_b"]
            self.assertEqual(yt_itp["best_hours"][0], 21)
            self.assertEqual(yt_itp["best_weekdays"][0], 5)  # Sabato
            # Verifica propagazione cross-platform su TikTok
            self.assertEqual(data["profiles"]["tiktok"]["channel_b"]["best_hours"][0], 21)

    def test_adapt_schedule_profile_tolerates_non_numeric_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            yt_props = tmp_p / "yt_audit_proposals.json"
            prof_p = tmp_p / "scheduler_profile.json"
            yt_props.write_text(json.dumps([
                {"video_id": "bad", "channel": "channel_b", "current": {
                    "published_at": "2026-11-07T20:00:00Z",
                    "views_per_day": "n/a", "engagement_rate": "n/a", "is_short": False,
                }},
                {"video_id": "v1", "channel": "channel_b", "current": {
                    "published_at": "2026-11-14T20:00:00Z",
                    "views_per_day": 600, "engagement_rate": 0.09, "is_short": False,
                }},
                {"video_id": "v2", "channel": "channel_b", "current": {
                    "published_at": "2026-11-21T20:00:00Z",
                    "views_per_day": 500, "engagement_rate": 0.08, "is_short": False,
                }},
                {"video_id": "v3", "channel": "channel_b", "current": {
                    "published_at": "2026-11-07T10:00:00Z",
                    "views_per_day": 20, "engagement_rate": 0.01, "is_short": False,
                }},
            ]), encoding="utf-8")

            msg = ss.adapt_schedule_profile(
                history_path=str(tmp_p / "missing_hist.json"),
                yt_proposals_path=str(yt_props),
                social_proposals_path=str(tmp_p / "missing_soc.json"),
                profile_path=str(prof_p),
                min_samples=3,
                now_utc=datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc),
            )
            self.assertTrue(msg.startswith("✅"))
            self.assertTrue(prof_p.is_file())

    def test_save_scheduler_profile_is_atomic_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof_p = Path(tmp) / "nested" / "scheduler_profile.json"
            data = {"version": 3, "updated_at": "2026-11-27T10:00:00+00:00", "profiles": {"youtube": {"channel_a": {"best_hours": [21]}}}}
            ss.save_scheduler_profile(data, str(prof_p))
            self.assertTrue(prof_p.is_file())
            self.assertEqual(json.loads(prof_p.read_text(encoding="utf-8")), data)
            self.assertEqual(list(prof_p.parent.glob(".*.tmp")), [])

    def test_compute_best_schedule_uses_learned_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof_p = Path(tmp) / "scheduler_profile.json"
            prof_p.write_text(json.dumps({
                "version": 2,
                "updated_at": "2026-11-25T07:00:00+00:00",
                "profiles": {
                    "instagram": {
                        "channel_a": {
                            "best_hours": [22],
                            "best_weekdays": [3, 4],  # Giovedi #1
                            "samples": 10,
                            "avg_score": 120.0,
                        }
                    }
                },
            }), encoding="utf-8")
            # Mercoledi 25/11 10:00 UTC -> Giovedi 26/11 e top day appreso con fascia 22:00 CET (21:00 UTC)
            now = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)
            iso_utc, label = ss.compute_best_schedule(
                "instagram",
                artist="Channel A",
                market="Italian",
                now_utc=now,
                profile_path=str(prof_p),
            )
            self.assertEqual(iso_utc, "2026-11-26T21:00:00Z")
            self.assertTrue(label.startswith("Gio 26/11 22:00"))

    def test_fallback_loop_is_bounded_when_every_slot_conflicts(self):
        now = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)
        booked = [now + timedelta(hours=h) for h in (1, 8, 15)]
        with patch.object(ss, "has_schedule_conflict", return_value=True):
            iso_utc, label = ss.compute_best_schedule(
                "youtube",
                artist="Channel A",
                market="Italian",
                now_utc=now,
                booked_datetimes_utc=booked,
                search_days=1,
            )
        self.assertTrue(iso_utc)
        self.assertTrue(label)

    def test_release_sync_short_avoids_booked_slot(self):
        anchor = datetime(2026, 1, 10, 18, 0, tzinfo=timezone.utc)
        booked_short = anchor + timedelta(hours=6)
        with patch.object(ss, "compute_best_schedule", return_value=("2026-01-10T18:00:00Z", "Sab 10/01 19:00 CET")):
            res = ss.compute_release_day_sync_schedule(
                now_utc=anchor,
                booked_by_platform={"youtube_short": [booked_short]},
            )
        short_dt = ss.parse_utc_iso(res["youtube_short"]["iso_utc"])
        self.assertIsNotNone(short_dt)
        self.assertGreaterEqual(
            abs((short_dt - booked_short).total_seconds()), ss.YT_MIN_GAP_HOURS * 3600
        )


if __name__ == "__main__":
    unittest.main()
