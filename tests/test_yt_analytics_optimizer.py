import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import optimize_prompts as op
import yt_analytics_client as ytac
import yt_catalog_audit as yca


class TestYtAnalyticsOptimizer(unittest.TestCase):
    def test_fetch_video_analytics_parses_rows_correctly(self):
        mock_svc = MagicMock()
        mock_svc.reports().query().execute.return_value = {
            "columnHeaders": [
                {"name": "video"},
                {"name": "views"},
                {"name": "estimatedMinutesWatched"},
                {"name": "averageViewDuration"},
                {"name": "averageViewPercentage"},
                {"name": "subscribersGained"},
                {"name": "subscribersLost"},
                {"name": "shares"},
            ],
            "rows": [
                ["vid_hit", 1200, 1850.5, 92.5, 64.2, 18, 2, 35],
                ["vid_weak", 500, 190.0, 22.8, 21.5, 1, 1, 2],
            ],
        }
        data, perm_err = ytac.fetch_video_analytics_by_channel(
            "itphonk", ["vid_hit", "vid_weak"], service=mock_svc
        )
        self.assertFalse(perm_err)
        self.assertEqual(data["vid_hit"]["avg_view_pct"], 64.2)
        self.assertEqual(data["vid_hit"]["net_subscribers"], 16)
        self.assertEqual(data["vid_hit"]["shares"], 35)
        self.assertGreater(data["vid_hit"]["subs_per_1k_views"], 10.0)
        self.assertEqual(data["vid_weak"]["avg_view_pct"], 21.5)

    def test_fetch_video_analytics_handles_403_scope_gracefully(self):
        mock_svc = MagicMock()
        mock_svc.reports().query().execute.side_effect = RuntimeError("HttpError 403 insufficient authentication scopes")
        data, perm_err = ytac.fetch_video_analytics_by_channel("spim", ["v1"], service=mock_svc)
        self.assertEqual(data, {})
        self.assertTrue(perm_err)

    def test_diagnose_video_bottleneck_distinguishes_ctr_vs_retention_vs_subs(self):
        self.assertEqual(
            ytac.diagnose_video_bottleneck({"views": 300, "views_per_day": 15.0, "avg_view_pct": 24.0, "net_subscribers": 0}, is_short=False),
            "weak_intro_retention",
        )
        self.assertEqual(
            ytac.diagnose_video_bottleneck({"views": 120, "views_per_day": 3.0, "avg_view_pct": 62.0, "net_subscribers": 0}, is_short=False),
            "weak_packaging_ctr",
        )
        self.assertEqual(
            ytac.diagnose_video_bottleneck({"views": 800, "views_per_day": 40.0, "avg_view_pct": 55.0, "net_subscribers": 12}, is_short=False),
            "subscriber_magnet",
        )

    def test_compute_normalized_score_rewards_retention_and_net_subs(self):
        base = {"views": 1000, "likes": 50, "comments": 5}
        low_ret = {**base, "avg_view_pct": 22.0, "net_subscribers": 0}
        high_ret = {**base, "avg_view_pct": 68.0, "net_subscribers": 15}
        self.assertGreater(
            op.compute_normalized_score(high_ret, days_online=5),
            op.compute_normalized_score(low_ret, days_online=5),
        )

    @patch("optimize_prompts.ytac.fetch_all_channels_analytics")
    @patch("optimize_prompts.build")
    def test_refresh_youtube_stats_merges_data_and_analytics_api(self, mock_build, mock_an):
        mock_yt = MagicMock()
        mock_build.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "v_long_1",
                "snippet": {"publishedAt": "2026-11-20T12:00:00Z", "title": "Saluta Antonio Funk"},
                "statistics": {"viewCount": "600", "likeCount": "45", "commentCount": "6"},
            }]
        }
        mock_an.return_value = (
            {
                "v_long_1": {
                    "analytics_views": 600,
                    "watch_minutes": 920.0,
                    "avg_view_duration_s": 92.0,
                    "avg_view_pct": 61.5,
                    "subscribers_gained": 10,
                    "subscribers_lost": 1,
                    "net_subscribers": 9,
                    "subs_per_1k_views": 15.0,
                    "shares": 14,
                }
            },
            False,
        )
        history = [{"title": "Saluta Antonio Funk", "channel": "ItPhonk", "youtube_video_ids": ["v_long_1"]}]
        updated = op.refresh_youtube_stats(history)
        self.assertEqual(updated, 1)
        st = history[0]["yt_stats"]
        self.assertEqual(st["avg_view_pct"], 61.5)
        self.assertEqual(st["net_subscribers"], 9)
        self.assertEqual(st["bottleneck_diagnosis"], "subscriber_magnet")

    def test_yt_catalog_audit_analytics_diagnostics_boosts_opportunity_score(self):
        v_ctr = {
            "channel": "itphonk",
            "video_id": "v_ctr",
            "privacy_status": "public",
            "title": "Solid Track Title Here For Phonk",
            "description": "Descrizione completa #phonk #itphonk #music " + ("a" * 150),
            "tags": ["a", "b", "c", "d", "e", "f"],
            "category_id": "10",
            "default_language": "it",
            "default_audio_language": "it",
            "is_short": False,
            "views": 150,
            "likes": 8,
            "comments": 1,
            "views_per_day": 3.0,
            "engagement_rate": 0.05,
            "bottleneck_diagnosis": "weak_packaging_ctr",
            "diagnostic_flags": [],
        }
        base_score = yca.opportunity_score(v_ctr)
        an_stats = yca.apply_analytics_diagnostics([v_ctr])
        boosted_score = yca.opportunity_score(v_ctr)
        self.assertEqual(an_stats["low_ctr_high_retention"], 1)
        self.assertIn("low_ctr_high_retention", v_ctr["diagnostic_flags"])
        self.assertGreater(boosted_score, base_score)


if __name__ == "__main__":
    unittest.main()
