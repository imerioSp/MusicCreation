import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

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
            if urlparse(url).hostname == "rss.marketingtools.apple.com":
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

    def test_collect_7day_trends_refetches_when_disk_cache_ttl_expires(self):
        calls = {"n": 0}
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

        def _fake_get(url, headers=None, timeout=6):
            calls["n"] += 1
            if urlparse(url).hostname == "rss.marketingtools.apple.com":
                return _DummyResp(
                    200,
                    json_data={
                        "feed": {
                            "results": [
                                {"name": "Track Cache", "artistName": "Artista", "releaseDate": "2026-11-30"}
                            ]
                        }
                    },
                )
            return _DummyResp(
                200,
                text="""<?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0"><channel>
                  <item>
                    <title>Meme Cache TTL - News</title>
                    <pubDate>Mon, 30 Nov 2026 12:00:00 GMT</pubDate>
                  </item>
                </channel></rss>""",
            )

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "trends_cache.json"
            ts.collect_7day_trends(
                now_utc=now,
                days=7,
                cache_path=cache_file,
                ttl_hours=3.0,
                max_workers=6,
                total_timeout_s=5.0,
                http_get=_fake_get,
            )
            first_calls = calls["n"]
            self.assertGreater(first_calls, 0)

            payload = json.loads(cache_file.read_text(encoding="utf-8"))
            original_ts = float(payload["fetched_at_ts"])
            payload["fetched_at_ts"] = original_ts - (4 * 3600)
            cache_file.write_text(json.dumps(payload), encoding="utf-8")

            refreshed = ts.collect_7day_trends(
                now_utc=now,
                days=7,
                cache_path=cache_file,
                ttl_hours=3.0,
                max_workers=6,
                total_timeout_s=5.0,
                http_get=_fake_get,
            )
            self.assertFalse(refreshed["cached"])
            self.assertGreater(calls["n"], first_calls)
            self.assertTrue(any("Meme Cache TTL" in it["title"] for it in refreshed["items"]))
            rewritten = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertGreater(float(rewritten["fetched_at_ts"]), original_ts - (4 * 3600))

    def test_parallel_deadline_returns_healthy_items_even_if_one_endpoint_stalls(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        release_stall = threading.Event()

        def _mixed_get(url, headers=None, timeout=6):
            parsed = urlparse(url)
            path_parts = [p.lower() for p in parsed.path.split("/") if p]
            if "us" in path_parts:
                release_stall.wait(timeout=5.0)
                return _DummyResp(504, text="stalled")
            if parsed.hostname == "rss.marketingtools.apple.com":
                return _DummyResp(
                    200,
                    json_data={"feed": {"results": [{"name": "Fast Hit", "artistName": "DJ"}]}},
                )
            return _DummyResp(500, text="err")

        try:
            t0 = time.monotonic()
            bundle = ts.collect_7day_trends(
                now_utc=now,
                days=7,
                cache_path=None,
                max_workers=16,
                total_timeout_s=0.4,
                http_get=_mixed_get,
            )
            elapsed = time.monotonic() - t0
        finally:
            release_stall.set()

        self.assertLess(elapsed, 1.5)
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
                "channel": "Channel B",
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


if __name__ == "__main__":
    unittest.main()
