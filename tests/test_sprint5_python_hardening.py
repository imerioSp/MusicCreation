import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from analytics.dashboard import AnalyticsDashboard
from api import command_usage as cu
from api import kv_store


class TestSprint5PythonHardening(unittest.TestCase):
    def setUp(self):
        cu.clear_usage_cache()

    def test_kv_store_get_set_and_incr_with_upstash_env(self):
        with patch.dict(
            os.environ,
            {"UPSTASH_REDIS_REST_URL": "https://demo.upstash.io", "UPSTASH_REDIS_REST_TOKEN": "tok123"},
            clear=False,
        ):
            self.assertTrue(kv_store.is_kv_configured())
            fake_get = MagicMock()
            fake_get.raise_for_status = MagicMock()
            fake_get.json.return_value = {"result": '{"counts": {"status": 4}}'}
            fake_post = MagicMock()
            fake_post.raise_for_status = MagicMock()
            fake_post.json.return_value = {"result": 5}

            with patch.object(kv_store._KV_SESSION, "get", return_value=fake_get) as m_get, \
                 patch.object(kv_store._KV_SESSION, "post", return_value=fake_post) as m_post:
                data = kv_store.kv_get_json("mc:test:key", default={})
                self.assertEqual(data, {"counts": {"status": 4}})
                self.assertTrue(kv_store.kv_set_json("mc:test:key", {"counts": {"status": 5}}))
                self.assertEqual(kv_store.kv_incr("mc:clicks:tiki_taka"), 5)
                m_get.assert_called_once()
                self.assertEqual(m_post.call_count, 2)

    def test_command_usage_prefers_kv_over_github_when_configured(self):
        with patch.dict(
            os.environ,
            {"UPSTASH_REDIS_REST_URL": "https://demo.upstash.io", "UPSTASH_REDIS_REST_TOKEN": "tok123"},
            clear=False,
        ):
            with patch("api.command_usage.kv_store.kv_get_json", return_value={"counts": {"costi": 2}}), \
                 patch("api.command_usage.kv_store.kv_set_json", return_value=True) as m_set, \
                 patch("api.command_usage._http_put") as m_gh_put:
                out = cu.record_command_usage("/costi", "example-owner", "MusicCreation", {"Authorization": "Bearer real_tok"})
            self.assertEqual(out["counts"]["costi"], 3)
            m_set.assert_called_once()
            m_gh_put.assert_not_called()

    def test_requirements_core_exists_and_contains_core_deps(self):
        req_core = Path(__file__).resolve().parents[1] / "requirements-core.txt"
        self.assertTrue(req_core.is_file())
        txt = req_core.read_text(encoding="utf-8").lower()
        for pkg in ("google-genai", "google-api-python-client", "pydantic", "requests"):
            self.assertIn(pkg, txt)

    def test_analytics_dashboard_formats_telegram_summary_for_weekly_pulse(self):
        dash = AnalyticsDashboard(data_dir=None)
        summary = dash.format_telegram_summary([
            {"timestamp": "2026-12-01T10:00:00+00:00", "total_tokens": 1200},
            {"timestamp": "2026-12-03T10:00:00+00:00", "total_tokens": 800},
        ])
        self.assertIn("2,000", summary)
        self.assertIn("2026-12-01", summary)
        self.assertIn("2026-12-03", summary)


if __name__ == "__main__":
    unittest.main()
