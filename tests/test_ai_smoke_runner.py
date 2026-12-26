import os
import unittest
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

from scripts import ai_smoke_test as smoke


class TestAISmokeRunner(unittest.TestCase):
    def test_smoke_runner_uses_free_model_cascade(self):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs["payload"]["model"]))
            if len(calls) == 1:
                return {"choices": [{"message": {"content": "OK"}}], "usage": {"total_tokens": 5}}
            return {"choices": [{"message": {"content": '{"status": "ok", "bpm": 145}'}}], "usage": {"total_tokens": 12}}

        env = {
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
