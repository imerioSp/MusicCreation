import json
import subprocess
import sys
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



    def test_2027_rates(self):
        expected = {
            "gemini-3.8-flash": (1.50, 7.50, 0.15),
            "gemini-3.6-flash": (1.50, 7.50, 0.15),
            "gemini-3.5-flash": (1.50, 7.50, 0.15),
            "gemini-3.5-flash-lite": (0.30, 2.50, 0.03),
            "gemini-3.1-flash-lite": (0.25, 1.50, 0.025),
            "gemini-3.1-flash-lite-image": (0.25, 1.50, 0.25),
            "gemini-4-hydrogen": (1.50, 7.50, 0.075),
        }
        env = {"GEMINI_INPUT_PER_1M": "", "GEMINI_OUTPUT_PER_1M": "", "GEMINI_CACHED_PER_1M": ""}
        resp = SimpleNamespace(usage_metadata=SimpleNamespace(
            prompt_token_count=1_000_000,
            cached_content_token_count=200_000,
            candidates_token_count=400_000,
            thoughts_token_count=100_000,
            total_token_count=1_500_000,
        ))
        with patch.dict(os.environ, env):
            for model, (inp, out, cached) in expected.items():
                with self.subTest(model=model):
                    tracker = ut.RunUsageTracker("rates.py")
                    tracker.record_response(model, resp)
                    self.assertAlmostEqual(
                        tracker.calls[0]["cost_usd"], 0.8 * inp + 0.2 * cached + 0.5 * out, places=6
                    )

    def test_2027_media_rates_and_overrides(self):
        env = {"GEMINI_IMAGE_COST_USD": "", "GEMINI_AUDIO_COST_USD": ""}
        with patch.dict(os.environ, env):
            tracker = ut.RunUsageTracker("media.py")
            tracker.record_response("lyria-3.5", None, extra_kind="audio")
            tracker.record_response("gemini-3.1-flash-lite-image", None, extra_kind="image")
            audio = SimpleNamespace(usage_metadata=SimpleNamespace(
                prompt_token_count=1_000_000,
                prompt_tokens_details=[SimpleNamespace(modality="AUDIO", token_count=500_000)],
            ))
            tracker.record_response("gemini-3.1-flash-lite", audio)
            image = SimpleNamespace(usage_metadata=SimpleNamespace(
                candidates_token_count=1120,
                candidates_tokens_details=[SimpleNamespace(modality="IMAGE", token_count=1120)],
            ))
            tracker.record_response("gemini-3.1-flash-lite-image", image, extra_kind="image")
            with patch.dict(os.environ, {"GEMINI_IMAGE_COST_USD": "0.1", "GEMINI_AUDIO_COST_USD": "0.2"}):
                tracker.record_response("gemini-3.1-flash-lite-image", image, extra_kind="image")
                tracker.record_response("lyria-3.5", None, extra_kind="audio")
        costs = [c["cost_usd"] for c in tracker.calls]
        for actual, wanted in zip(costs, [0.08, 0.0336, 0.375, 0.0336, 0.10168, 0.2]):
            self.assertAlmostEqual(actual, wanted, places=6)


class TestTextModelDefault(unittest.TestCase):
    def _load(self, value):
        env = dict(os.environ)
        env.pop("GEMINI_TEXT_MODEL", None)
        if value is not None:
            env["GEMINI_TEXT_MODEL"] = value
        code = (
            "from tests.support._ai_guard import install_ai_guard; install_ai_guard(); "
            "import ai_config, translate_song_autonomous as tr; "
            "print(ai_config.TEXT_MODEL); print(ai_config.FALLBACK_TEXT_MODEL); print(tr.TEXT_MODEL)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env, capture_output=True, text=True, check=True,
        )
        return result.stdout.strip().splitlines()[-3:]

    def test_default_and_env_override(self):
        for value, expected in [(None, "gemini-3.1-flash-lite"), ("  ", "gemini-3.1-flash-lite"),
                                (" gemini-3.8-flash ", "gemini-3.8-flash")]:
            with self.subTest(value=value):
                self.assertEqual(self._load(value), [expected] * 3)


if __name__ == "__main__":
    unittest.main()
