import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"

import generate_ideas as gi
import trend_sources as ts


class _DummyResp:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data if json_data is not None else {}

    def json(self):
        return self._json


class TestIdeasPerformanceAndCache(unittest.TestCase):
    def test_collect_7day_trends_parallel_and_disk_cache_ttl(self):
        calls = {"n": 0}
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

        def _fake_get(url, headers=None, timeout=6):
            calls["n"] += 1
            if "marketingtools.apple.com" in url:
                return _DummyResp(
                    200,
                    json_data={
                        "feed": {
                            "results": [
                                {"name": "Track Nuovo", "artistName": "Artista", "releaseDate": "2026-11-30"}
                            ]
                        }
                    },
                )
            return _DummyResp(
                200,
                text="""<?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0"><channel>
                  <item>
                    <title>Meme Fresco 7gg - News</title>
                    <pubDate>Mon, 30 Nov 2026 12:00:00 GMT</pubDate>
                  </item>
                </channel></rss>""",
            )

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "trends_cache.json"
            b1 = ts.collect_7day_trends(
                now_utc=now,
                days=7,
                cache_path=cache_file,
                ttl_hours=3.0,
                max_workers=6,
                total_timeout_s=5.0,
                http_get=_fake_get,
            )
            self.assertFalse(b1["cached"])
            self.assertGreater(len(b1["items"]), 0)
            first_calls = calls["n"]

            # Seconda chiamata entro TTL -> cache hit, 0 nuove chiamate HTTP
            b2 = ts.collect_7day_trends(
                now_utc=now,
                days=7,
                cache_path=cache_file,
                ttl_hours=3.0,
                http_get=_fake_get,
            )
            self.assertTrue(b2["cached"])
            self.assertEqual(calls["n"], first_calls)

    def test_parallel_deadline_returns_healthy_items_even_if_one_endpoint_stalls(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

        def _mixed_get(url, headers=None, timeout=6):
            if "/us/" in url:
                time.sleep(2.5)
            if "marketingtools.apple.com" in url:
                return _DummyResp(
                    200,
                    json_data={"feed": {"results": [{"name": "Fast Hit", "artistName": "DJ"}]}},
                )
            return _DummyResp(500, text="err")

        t0 = time.monotonic()
        bundle = ts.collect_7day_trends(
            now_utc=now,
            days=7,
            cache_path=None,
            max_workers=6,
            total_timeout_s=0.6,
            http_get=_mixed_get,
        )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.8)
        self.assertTrue(any("Fast Hit" in it["title"] for it in bundle["items"]))

    def test_filter_novel_trend_items_drops_history_duplicates(self):
        items = [
            {"platform": "TikTok", "region": "Italia", "title": "Ciao Sono Gerry Scotti Funk"},
            {"platform": "Apple Music", "region": "Italia", "title": "Nuova Hit Dicembre — Artista"},
        ]
        filtered = ts.filter_novel_trend_items(
            items,
            exclude_titles=["Ciao Sono Gerry Scotti Funk / Phonk", "Baile Inolvidable"],
        )
        self.assertEqual(len(filtered), 1)
        self.assertIn("Nuova Hit Dicembre", filtered[0]["title"])

    def test_validate_and_normalize_ideas_fills_defaults_and_skips_invalid(self):
        raw = [
            {"title": "", "prompt": "missing title"},
            {
                "channel": "ItPhonk",
                "priority": "altissima",
                "title": "Nuovo Meme Phonk",
                "prompt": "Brazilian phonk 145 BPM",
                "platforms": ["TikTok", "Spotify"],
                "regions": ["Italia"],
            },
        ]
        out = gi.validate_and_normalize_ideas(
            raw, {"start_date": "2026-11-24", "end_date": "2026-12-01"}
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["priority"], "MEDIA")
        self.assertEqual(out[0]["trend_window"], "2026-11-24..2026-12-01")
        self.assertEqual(out[0]["platforms"], ["TikTok", "Spotify"])

    def test_ideas_workflow_has_pip_cache_and_timeout(self):
        wf = Path(".github/workflows/ideas_cron.yml").read_text(encoding="utf-8")
        self.assertIn("timeout-minutes:", wf)
        self.assertIn("TREND_CACHE_TTL_HOURS:", wf)
        self.assertTrue("cache: 'pip'" in wf or 'cache: "pip"' in wf)

    def test_generate_new_ideas_builds_7d_addendum_only_once(self):
        with patch.object(
            gi,
            "build_7day_research_addendum",
            return_value=("ADDENDUM", {"start_date": "2026-11-24", "end_date": "2026-12-01"}),
        ) as m_build, patch.object(gi, "_call_with_retry", return_value=[]):
            out = gi.generate_new_ideas(
                [{"title": "Vecchio meme", "status": "approved", "channel": "ItPhonk", "genre": "Phonk"}]
            )
        self.assertEqual(out, [])
        self.assertEqual(m_build.call_count, 1)

    def test_send_to_telegram_shows_meta_once_and_tolerates_non_string_platforms(self):
        idea = {
            "id": "1_1",
            "channel": "ItPhonk",
            "priority": "ALTA",
            "title": "Meme Test",
            "genre": "Brazilian Phonk",
            "market": "Italian",
            "summary": "Riepilogo",
            "prompt": "Brazilian phonk 145 BPM",
            "platforms": ["TikTok", 123],
            "regions": ["Italia"],
            "evidence": "Top 10 Apple Music IT",
        }
        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        with patch.object(gi.requests, "post", return_value=fake_resp) as m_post:
            gi.send_to_telegram(idea)
        text = m_post.call_args.kwargs["json"]["text"]
        self.assertEqual(text.count("Piattaforme (7gg):"), 1)
        self.assertIn("123", text)
        self.assertIn("Segnale 7gg:", text)

    def test_is_within_last_n_days_falls_back_on_invalid_days(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        self.assertTrue(
            ts.is_within_last_n_days("Mon, 30 Nov 2026 10:00:00 GMT", now_utc=now, days="non-numerico")
        )


if __name__ == "__main__":
    unittest.main()
