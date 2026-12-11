import os
import unittest
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import prompt_adapter as pa
from scripts import ai_smoke_test as smoke


class TestAISmokeRunnerAndMetaProfile(unittest.TestCase):
    def test_prompt_adapter_recognizes_meta_muse_profile(self):
        prof = pa.detect_model_profile("meta/muse-ember-1.1", task_kind="song_lyrics", provider="meta_muse")
        self.assertEqual(prof["name"], "meta_muse")
        self.assertTrue(prof["strip_cot_nudges"])
        self.assertEqual(prof["json_temperature_cap"], 0.2)
        self.assertGreaterEqual(prof["max_prompt_chars"], 250_000)

        prof_cli = pa.detect_model_profile("meta/muse-ember-1.1", task_kind="code_review", provider="opencode")
        self.assertEqual(prof_cli["name"], "meta_muse")

    def test_smoke_runner_uses_meta_muse_when_flag_is_1(self):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs["payload"]["model"]))
            if len(calls) == 1:
                return {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 5}}
            return {"choices": [{"message": {"content": '{"status": "ok", "bpm": 145}'}}], "usage": {"total_tokens": 12}}

        env = {
            "AI_TEST_USE_META_MUSE": "1",
            "META_MUSE_API_KEY": "meta-test-key",
            "META_MUSE_MODEL": "muse-ember-1.1",
            "OPENROUTER_API_KEY": "or-test-key",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router._http_post_json", side_effect=fake_post), \
                 patch("ai_quality_tracker.record_run"):
                res = smoke.run_smoke_test()

        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "meta_muse")
        self.assertEqual(res["text_model"], "meta/muse-ember-1.1")
        self.assertEqual(res["json_model"], "meta/muse-ember-1.1")
        self.assertTrue(all(u.startswith("https://api.meta.ai/v1/") for u, _ in calls))

    def test_smoke_runner_switches_to_free_model_when_flag_is_0(self):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs["payload"]["model"]))
            if len(calls) == 1:
                return {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 5}}
            return {"choices": [{"message": {"content": '{"status": "ok", "bpm": 145}'}}], "usage": {"total_tokens": 12}}

        env = {
            "AI_TEST_USE_META_MUSE": "0",
            "META_MUSE_API_KEY": "meta-test-key",
            "META_MUSE_ENABLED": "1",
            "OPENROUTER_API_KEY": "or-test-key",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3-ultra:free"]):
                with patch("free_ai_router._http_post_json", side_effect=fake_post), \
                     patch("ai_quality_tracker.record_run"):
                    res = smoke.run_smoke_test()

        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "free")
        self.assertTrue(res["json_model"].startswith("openrouter/"))
        self.assertTrue(all("openrouter.ai" in u for u, _ in calls))


if __name__ == "__main__":
    unittest.main()
