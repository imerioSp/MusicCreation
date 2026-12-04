import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

os.environ["TESTING"] = "1"

import free_ai_router as far
import prompt_registry
import trend_sources as ts


class TestRoutingGTrendsAndUserPrompts(unittest.TestCase):
    def test_code_cascade_order_opencode_free_then_cheap_then_openrouter_then_gemini(self):
        self.assertEqual(
            far.get_provider_priority("code_review"),
            ["opencode_free", "opencode_cheap", "openrouter_free"],
        )
        self.assertEqual(
            far.get_provider_priority("text"),
            ["openrouter_free", "opencode_free", "opencode_cheap"],
        )

        called = []

        def fake_post(url, **kwargs):
            model_id = (kwargs.get("payload") or {}).get("model", "")
            called.append((url, model_id))
            if "deepseek-v4.1-flash-free" in model_id:
                raise RuntimeError("429 free exhausted")
            if "gpt-6-luna" in model_id:
                return {
                    "choices": [{"message": {"content": "Fix applicato da OpenCode Economico"}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                }
            raise AssertionError(f"Non doveva chiamare {url} / {model_id}")

        env = {
            "FREE_AI_ROUTER_ENABLED": "1",
            "OPENCODE_API_KEY": "oc-live",
            "OPENROUTER_API_KEY": "or-live",
            "OPENCODE_USE_GO": "0",
            "OPENCODE_ALLOW_CHEAP_PAID": "1",
        }
        with patch.dict(os.environ, env):
            with patch("free_ai_router.discover_opencode_free_models", return_value=["deepseek-v4.1-flash-free"]):
                with patch("free_ai_router.discover_opencode_cheap_paid_models", return_value=["gpt-6-luna"]):
                    with patch("free_ai_router.discover_openrouter_free_models", return_value=["openrouter/free"]):
                        with patch("free_ai_router._http_post_json", side_effect=fake_post):
                            resp, used = far.generate_with_free_cascade(
                                lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                                model="gemini-3.8-flash",
                                contents="Review diff",
                                task_kind="code_review",
                            )
        self.assertEqual(resp.provider, "opencode_cheap")
        self.assertIn("gpt-6-luna", used)
        self.assertEqual(len(called), 2)

    def test_google_trends_rising_7d_filters_old_and_low_and_sorts_by_growth(self):
        now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:ht="https://trends.google.com/trending/rss">
          <channel>
            <item>
              <title>Trend Piccolo</title>
              <pubDate>Thu, 03 Dec 2026 10:00:00 GMT</pubDate>
              <ht:approx_traffic>500+</ht:approx_traffic>
            </item>
            <item>
              <title>Meme Esplosivo Italia</title>
              <pubDate>Wed, 02 Dec 2026 12:00:00 GMT</pubDate>
              <ht:approx_traffic>200K+</ht:approx_traffic>
            </item>
            <item>
              <title>Hit In Crescita</title>
              <pubDate>Tue, 01 Dec 2026 12:00:00 GMT</pubDate>
              <ht:approx_traffic>50K+</ht:approx_traffic>
            </item>
            <item>
              <title>Trend Vecchio 15gg</title>
              <pubDate>Wed, 18 Nov 2026 12:00:00 GMT</pubDate>
              <ht:approx_traffic>500K+</ht:approx_traffic>
            </item>
          </channel>
        </rss>"""
        items = ts.parse_google_trends_rising_7d(
            xml, region="Italia", country_label="IT", now_utc=now, days=7, min_traffic=1000
        )
        self.assertEqual(len(items), 2)
        self.assertIn("Meme Esplosivo Italia", items[0]["title"])
        self.assertIn("200K+", items[0]["title"])
        self.assertEqual(items[0]["trend_status"], "rising")
        self.assertIn("Hit In Crescita", items[1]["title"])

    def test_render_user_prompt_centralized_templates(self):
        prompt_registry.clear_registry_cache()
        p_ideas = prompt_registry.render_user_prompt(
            "generate_ideas.daily_trends",
            variables={
                "today_iso": "2026-12-04",
                "all_titles_json": "[]",
                "approved_json": "[]",
                "rejected_json": "[]",
            },
        )
        self.assertIn("Google Trends", p_ideas)
        self.assertIn("ultimi 7 giorni", p_ideas)
        self.assertIn("2026-12-04", p_ideas)


if __name__ == "__main__":
    unittest.main()
