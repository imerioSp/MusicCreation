import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import ai_config
import comments_monitor as cm
import usage_tracker as ut


class TestAiOptimizationBlock1(unittest.TestCase):
    def test_build_genai_config_sets_system_instruction_temp_and_thinking(self):
        cfg = ai_config.build_genai_config(
            system_instruction="Regole di sistema",
            temperature=0.2,
            thinking_budget=0,
        )
        self.assertIsNotNone(cfg)
        self.assertEqual(cfg.system_instruction, "Regole di sistema")
        self.assertAlmostEqual(cfg.temperature, 0.2)
        if hasattr(cfg, "thinking_config") and cfg.thinking_config is not None:
            self.assertEqual(cfg.thinking_config.thinking_budget, 0)

    def test_generate_with_fallback_switches_to_text_model_on_404(self):
        fake_client = MagicMock()
        fake_ok = SimpleNamespace(text='{"ok": true}')
        fake_client.models.generate_content.side_effect = [
            RuntimeError("404 NOT_FOUND: model gemini-2.5-flash-lite not found"),
            fake_ok,
        ]
        resp, used = ai_config.generate_with_fallback(
            fake_client, "gemini-2.5-flash-lite", "hello", fallback_model="gemini-3.8-flash"
        )
        self.assertIs(resp, fake_ok)
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(fake_client.models.generate_content.call_count, 2)

    def test_comments_prefilter_skips_emojis_and_spam_links_at_zero_cost(self):
        self.assertTrue(cm.should_prefilter_skip("🔥🔥🔥")[0])
        self.assertTrue(cm.should_prefilter_skip("ok")[0])
        self.assertTrue(cm.should_prefilter_skip("Check my promo https://spam.example.com")[0])
        self.assertFalse(cm.should_prefilter_skip("Bellissima! Fai la versione in spagnolo?")[0])

    def test_usage_tracker_prices_flash_lite_cheaper_than_flash(self):
        fake_resp = SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=100_000,
                cached_content_token_count=0,
                candidates_token_count=20_000,
                thoughts_token_count=0,
                total_token_count=120_000,
            )
        )
        t_lite = ut.RunUsageTracker("lite_test")
        t_lite.record_response("gemini-2.5-flash-lite", fake_resp)
        t_main = ut.RunUsageTracker("main_test")
        t_main.record_response("gemini-3.8-flash", fake_resp)
        self.assertLess(t_lite.summary()["cost_usd"], t_main.summary()["cost_usd"])


if __name__ == "__main__":
    unittest.main()
