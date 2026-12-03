from datetime import datetime, timedelta, timezone
import re
import unittest

import buffer_spotify_relaunch as bsr
import drive_social_audit as dsa
import smart_scheduler as ss


class TestSprint7SocialMediaManager(unittest.TestCase):
    def test_native_relaunch_copies_are_distinct_and_follow_platform_rules(self):
        rel = {
            "artist": "ItPhonk",
            "title": "Enrico Papi Funk",
            "spotify_url": "https://open.spotify.com/album/ABC123",
        }
        copies = bsr.build_relaunch_copies(rel, smart_link_base="https://music-creation-psi.vercel.app")

        # TikTok: zero link, max 4 hashtag di nicchia
        self.assertNotIn("http", copies["tiktok"].lower())
        self.assertLessEqual(copies["tiktok"].count("#"), 4)
        self.assertIn("#brazilianphonk", copies["tiktok"].lower())

        # Instagram: CTA salvataggio + rimando /go/itphonk in bio
        self.assertIn("salva", copies["instagram"].lower())
        self.assertIn("/go/itphonk", copies["instagram"].lower())

        # Threads: max 1 hashtag + link /go/<slug>?utm_source=threads
        self.assertLessEqual(copies["threads"].count("#"), 1)
        self.assertIn("https://music-creation-psi.vercel.app/go/enrico_papi_funk?utm_source=threads", copies["threads"])

        # Mai copia-incolla tra piattaforme
        self.assertNotEqual(copies["tiktok"], copies["instagram"])
        self.assertNotEqual(copies["instagram"], copies["threads"])

    def test_drive_social_audit_fallbacks_are_platform_native(self):
        caps = dsa._parse_captions_from_pack("", "Turbo Funk", "ItPhonk")
        self.assertNotEqual(caps["tiktok"], caps["instagram"])
        self.assertIn("/go/itphonk", caps["instagram"].lower())
        self.assertNotIn("http", caps["tiktok"].lower())

    def test_content_waterfall_generates_day0_day3_day7(self):
        wf_phonk = bsr.build_content_waterfall_copies("Tiki Taka", "ItPhonk", "Brazilian Phonk")
        self.assertEqual([s["day_offset"] for s in wf_phonk], [0, 3, 7])
        self.assertIn("Slowed + Reverb", wf_phonk[1]["label"])
        self.assertIn("Slowed + Reverb", wf_phonk[1]["copies"]["tiktok"])

        wf_dance = bsr.build_content_waterfall_copies("Chicken Potato", "spim ai project", "Eurodance")
        self.assertIn("Sped Up", wf_dance[1]["label"])

    def test_market_timezone_windows_english_global_and_spanish(self):
        now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

        iso_en, _lbl_en = ss.compute_best_schedule(
            "tiktok", artist="ItPhonk", market="Global Phonk", now_utc=now, use_learned_profile=False
        )
        dt_en_local = ss.parse_utc_iso(iso_en).astimezone(ss.resolve_timezone("Global Phonk"))
        self.assertIn(dt_en_local.hour, (17, 19, 21))

        iso_es, _lbl_es = ss.compute_best_schedule(
            "instagram", artist="spim ai project", market="Spanish", now_utc=now, use_learned_profile=False
        )
        dt_es_local = ss.parse_utc_iso(iso_es).astimezone(ss.resolve_timezone("Spanish"))
        self.assertIn(dt_es_local.hour, (20, 21, 22))

    def test_release_day_sync_concentrates_same_track_and_respects_24h_gap_other_tracks(self):
        now = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
        other_track_slot = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)
        plan = ss.compute_release_day_sync_schedule(
            artist="ItPhonk",
            market="Italian",
            now_utc=now,
            booked_by_platform={"youtube": [other_track_slot]},
            min_gap_hours=24.0,
        )
        yt_dt = ss.parse_utc_iso(plan["youtube"]["iso_utc"])
        sh_dt = ss.parse_utc_iso(plan["youtube_short"]["iso_utc"])
        tt_dt = ss.parse_utc_iso(plan["tiktok"]["iso_utc"])
        ig_dt = ss.parse_utc_iso(plan["instagram"]["iso_utc"])
        d3_dt = ss.parse_utc_iso(plan["waterfall_day3"]["iso_utc"])
        d7_dt = ss.parse_utc_iso(plan["waterfall_day7"]["iso_utc"])

        # Gap >= 24h rispetto all'altro brano
        self.assertGreaterEqual(abs((yt_dt - other_track_slot).total_seconds()), 24 * 3600)
        # Tutte le piattaforme dello stesso brano concentrate entro 60 minuti lo stesso giorno
        self.assertEqual((sh_dt - yt_dt), timedelta(minutes=15))
        self.assertEqual((tt_dt - yt_dt), timedelta(minutes=30))
        self.assertEqual((ig_dt - yt_dt), timedelta(minutes=45))
        # Waterfall +3gg e +7gg
        self.assertEqual((d3_dt - yt_dt), timedelta(days=3))
        self.assertEqual((d7_dt - yt_dt), timedelta(days=7))

    def test_golden_hour_comments_prioritized_first(self):
        try:
            import comments_monitor as cm
        except ImportError:
            self.skipTest("google-genai non installato in locale")
        now = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)
        history = [{"youtube_video_ids": ["v_new"], "yt_published_at": "2026-12-03T17:00:00Z"}]
        comments = [
            {"id": "yt_old", "video_id": "v_old", "published_at": "2026-12-01T10:00:00Z", "text": "Vecchio commento"},
            {"id": "yt_gh", "video_id": "v_new", "published_at": "2026-12-03T17:35:00Z", "text": "Drop incredibile!"},
        ]
        ordered = cm.prioritize_golden_hour_comments(comments, history, now_utc=now, golden_hours=2.0)
        self.assertEqual(ordered[0]["id"], "yt_gh")
        self.assertTrue(ordered[0]["is_golden_hour"])
        self.assertFalse(ordered[1]["is_golden_hour"])

    def test_pinned_launch_comment_contains_utm_smart_link_and_question(self):
        try:
            import main as mc_main
        except ImportError:
            self.skipTest("google-genai non installato in locale")
        txt = mc_main._build_pinned_launch_comment(
            {"display_title": "Tiki Taka", "slug": "tiki_taka"},
            is_short=False,
            smart_link_base="https://music-creation-psi.vercel.app",
        )
        self.assertIn("https://music-creation-psi.vercel.app/go/tiki_taka?utm_source=yt_pin", txt)
        self.assertIn("?", txt)


if __name__ == "__main__":
    unittest.main()
