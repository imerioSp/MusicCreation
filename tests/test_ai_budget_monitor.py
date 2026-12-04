from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_quality_tracker import AIUsageRouter, AIUsageTracker


class TestAIBudgetMonitorAndRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.test_dir = Path("tests/tmp_ai_budget")
        self.test_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.test_dir / "ai_usage_log.json"
        self.config_file = self.test_dir / "ai_budget_config.json"

    def tearDown(self) -> None:
        if self.log_file.exists():
            self.log_file.unlink()
        if self.config_file.exists():
            self.config_file.unlink()
        if self.test_dir.exists():
            try:
                self.test_dir.rmdir()
            except OSError:
                pass

    def test_log_usage_and_aggregated_report(self) -> None:
        AIUsageTracker.log_usage(
            module_name="social_audit",
            prompt_tokens=100,
            completion_tokens=50,
            model_name="gpt-4",
            cost=0.003,
            log_file=self.log_file,
        )
        AIUsageTracker.log_usage(
            module_name="social_audit",
            prompt_tokens=200,
            completion_tokens=100,
            model_name="gpt-4",
            cost=0.006,
            log_file=self.log_file,
        )

        report = AIUsageTracker.get_aggregated_report(period="daily", log_file=self.log_file)
        self.assertEqual(report["period"], "daily")
        self.assertEqual(report["total_tokens"], 450)
        self.assertAlmostEqual(report["total_cost"], 0.009)
        self.assertIn("social_audit", report["modules"])
        self.assertEqual(report["modules"]["social_audit"]["calls"], 2)

    def test_ai_usage_router_within_budget(self) -> None:
        config = {
            "daily_token_limit": 1000,
            "monthly_token_limit": 5000,
            "fallback_to_free_router": True,
            "pause_non_critical_crons": True,
        }
        self.config_file.write_text(json.dumps(config), encoding="utf-8")

        result = AIUsageRouter.check_and_route(
            module_name="social_audit",
            estimated_tokens=100,
            config_file=self.config_file,
            log_file=self.log_file,
        )
        self.assertFalse(result["exceeded"])
        self.assertEqual(result["routed_model"], "standard")

    def test_ai_usage_router_fallback(self) -> None:
        config = {
            "daily_token_limit": 200,
            "monthly_token_limit": 5000,
            "fallback_to_free_router": True,
            "pause_non_critical_crons": False,
        }
        self.config_file.write_text(json.dumps(config), encoding="utf-8")
        AIUsageTracker.log_usage(
            module_name="generate_ideas",
            prompt_tokens=150,
            completion_tokens=100,
            model_name="gpt-4",
            cost=0.01,
            log_file=self.log_file,
        )

        result = AIUsageRouter.check_and_route(
            module_name="generate_ideas",
            estimated_tokens=50,
            config_file=self.config_file,
            log_file=self.log_file,
        )
        self.assertTrue(result["exceeded"])
        self.assertTrue(result["forced_free"])
        self.assertEqual(result["routed_model"], "free_router/default")

    def test_ai_usage_router_pause_cron_or_raise(self) -> None:
        config = {
            "daily_token_limit": 100,
            "monthly_token_limit": 5000,
            "fallback_to_free_router": False,
            "pause_non_critical_crons": True,
        }
        self.config_file.write_text(json.dumps(config), encoding="utf-8")
        AIUsageTracker.log_usage(
            module_name="cron",
            prompt_tokens=80,
            completion_tokens=50,
            model_name="gpt-4",
            cost=0.005,
            log_file=self.log_file,
        )

        with self.assertRaises(RuntimeError):
            AIUsageRouter.check_and_route("cron", estimated_tokens=10, config_file=self.config_file, log_file=self.log_file)
