import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import usage_tracker as ut


class TestUsageTracker(unittest.TestCase):
    def test_tracks_tokens_and_ignores_empty_env_vars(self):
        fake_resp = SimpleNamespace(
            usage_metadata=SimpleNamespace(
                prompt_token_count=1000,
                cached_content_token_count=200,
                candidates_token_count=500,
                thoughts_token_count=100,
                total_token_count=1600,
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            log_file = os.path.join(tmp, "ai_usage_log.json")
            with patch.dict(os.environ, {"USD_TO_EUR_RATE": "", "GEMINI_INPUT_PER_1M": "", "AI_USAGE_TELEGRAM_NOTIFY": "0"}), \
                 patch.object(ut, "USAGE_LOG_FILE", log_file):
                tracker = ut.RunUsageTracker("test_script.py")
                tracker.record_response("gemini-3.8-flash", fake_resp, extra_kind="text")
                tracker.record_response("lyria-3.5", None, extra_kind="audio")
                summary = tracker.log_and_persist()

                self.assertEqual(summary["calls"], 2)
                self.assertEqual(summary["total_tokens"], 1600)
                self.assertGreater(summary["cost_usd"], 0.05)
                with open(log_file, encoding="utf-8") as fh:
                    saved = json.loads(fh.read())
                self.assertEqual(len(saved), 1)

    def test_rates_only_active_models_and_safe_fallback(self):
        self.assertFalse(any("gemini-2.5" in k for k in ut.DEFAULT_RATES_PER_1M))
        self.assertIn("gemini-3.8-flash", ut.DEFAULT_RATES_PER_1M)
        self.assertIn("gemini-3.5-flash-lite", ut.DEFAULT_RATES_PER_1M)

        fake_resp = SimpleNamespace(
            model_used="modello-ritirato-x",
            usage_metadata=SimpleNamespace(
                prompt_token_count=1_000_000,
                cached_content_token_count=0,
                candidates_token_count=0,
                thoughts_token_count=0,
                total_token_count=1_000_000,
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"GEMINI_INPUT_PER_1M": "", "AI_USAGE_TELEGRAM_NOTIFY": "0"}):
                tracker = ut.RunUsageTracker("fallback_check.py")
                tracker.record_response("modello-ritirato-x", fake_resp, extra_kind="text")
                entry = tracker.calls[0]
                self.assertEqual(entry["in_tokens"], 1_000_000)
                self.assertAlmostEqual(entry["cost_usd"], 0.15, places=4)

    def test_zero_calls_does_not_pollute_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = os.path.join(tmp, "ai_usage_log.json")
            with patch.object(ut, "USAGE_LOG_FILE", log_file):
                tracker = ut.RunUsageTracker("idle_script.py")
                summary = tracker.log_and_persist(notify_telegram=False)
                self.assertEqual(summary["calls"], 0)
                self.assertFalse(os.path.exists(log_file))


if __name__ == "__main__":
    unittest.main()
