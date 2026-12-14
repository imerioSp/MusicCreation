import os
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"

import generate_ideas as gi
import trend_sources as ts


class TestTrendSources7Days(unittest.TestCase):
    def test_is_within_last_n_days_strictly_filters_old_items(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        self.assertTrue(ts.is_within_last_n_days("Mon, 30 Nov 2026 10:00:00 GMT", now_utc=now, days=7))
        self.assertTrue(ts.is_within_last_n_days("Tue, 24 Nov 2026 20:00:00 GMT", now_utc=now, days=7))
        # 10 giorni fa -> deve essere scartato
        self.assertFalse(ts.is_within_last_n_days("Sat, 21 Nov 2026 10:00:00 GMT", now_utc=now, days=7))
        # Data invalida -> scartata
        self.assertFalse(ts.is_within_last_n_days("not-a-date", now_utc=now, days=7))

    def test_parse_rss_keeps_only_last_7_days_and_strips_publisher_suffix(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Nuovo meme virale su TikTok Italia - La Repubblica</title>
            <pubDate>Sun, 29 Nov 2026 14:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Vecchio meme di due mesi fa - Blog</title>
            <pubDate>Thu, 01 Oct 2026 14:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        items = ts.parse_rss_items_last_n_days(
            sample_xml,
            platform="TikTok",
            region="Italia",
            country_label="IT",
            now_utc=now,
            days=7,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Nuovo meme virale su TikTok Italia")
        self.assertEqual(items[0]["date"], "2026-11-29")

    def test_parse_rss_rejects_entity_expansion(self):
        bomb = """<?xml version="1.0"?>
        <!DOCTYPE rss [<!ENTITY boom "boom">]>
        <rss version="2.0"><channel><item><title>&boom;</title></item></channel></rss>"""
        self.assertEqual(
            ts.parse_rss_items_last_n_days(bomb, platform="TikTok", region="Italia", country_label="IT"),
            [],
        )
        self.assertEqual(
            ts.parse_google_trends_rising_7d(bomb, region="Italia", country_label="IT"),
            [],
        )

    def test_parse_apple_music_and_format_dossier_covers_all_platforms_and_regions(self):
        apple_payload = {
            "feed": {
                "results": [
                    {"name": "Hit Nuova", "artistName": "Artista IT", "releaseDate": "2026-11-27"}
                ]
            }
        }
        parsed = ts.parse_apple_music_chart_json(apple_payload, region="Italia", country_label="IT")
        self.assertEqual(len(parsed), 1)
        self.assertIn("Hit Nuova", parsed[0]["title"])

        dossier = ts.format_trends_dossier(
            {
                "window_days": 7,
                "start_date": "2026-11-24",
                "end_date": "2026-12-01",
                "items": parsed,
            }
        )
        for token in ("2026-11-24", "2026-12-01", "YouTube", "TikTok", "Spotify", "Apple Music", "Italia", "Europa", "USA"):
            self.assertIn(token, dossier)

    def test_build_7day_research_addendum_and_telegram_formatting(self):
        addendum, bundle = gi.build_7day_research_addendum(days=7)
        self.assertEqual(bundle["window_days"], 7)
        self.assertIn("SOLE ULTIME 7 GIORNATE", addendum)
        self.assertIn("Apple Music", addendum)
        self.assertIn("TikTok", addendum)

        idea = {
            "id": "777_3",
            "channel": "spim ai project (Traduzioni)",
            "priority": "ALTA",
            "title": "Test Hit 7gg (IT)",
            "genre": "Pop / Dance",
            "market": "Italian",
            "summary": "Hit della settimana",
            "prompt": "Upbeat pop 130 BPM",
            "platforms": ["TikTok", "Spotify", "Apple Music"],
            "regions": ["Italia", "Europa", "USA"],
            "evidence": "Top 5 Apple Music IT e viral su TikTok negli ultimi 7 giorni",
        }
        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        with patch.object(gi.requests, "post", return_value=fake_resp) as m_post:
            gi.send_to_telegram(idea)
        payload = m_post.call_args.kwargs["json"]
        self.assertIn("Apple Music", payload["text"])
        self.assertIn("Italia, Europa, USA", payload["text"])
        cbs = [b["callback_data"] for row in payload["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("approve_grok:777_3", cbs)
        self.assertIn("approve_auto:777_3", cbs)


if __name__ == "__main__":
    unittest.main()
