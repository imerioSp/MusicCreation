import unittest

from analytics.dashboard import AnalyticsDashboard


class TestAggregateTokenUsage(unittest.TestCase):
    def setUp(self):
        self.dashboard = AnalyticsDashboard(data_dir=None)

    def test_empty_data_returns_zeroed_result(self):
        result = self.dashboard.aggregate_token_usage([])
        self.assertEqual(
            result,
            {"total_tokens_used": 0, "period_start": "", "period_end": ""},
        )

    def test_prefers_total_tokens_used_key(self):
        result = self.dashboard.aggregate_token_usage(
            [
                {"total_tokens_used": 100, "token_count": 5, "token_usage": 7,
                 "period_start": "2026-01-01", "period_end": "2026-01-02"},
            ]
        )
        self.assertEqual(result["total_tokens_used"], 100)
        self.assertEqual(result["period_start"], "2026-01-01")
        self.assertEqual(result["period_end"], "2026-01-02")

    def test_fallback_to_token_count_key(self):
        result = self.dashboard.aggregate_token_usage(
            [{"token_count": 250, "period_start": "2026-02-01", "period_end": "2026-02-10"}]
        )
        self.assertEqual(result["total_tokens_used"], 250)
        self.assertEqual(result["period_start"], "2026-02-01")
        self.assertEqual(result["period_end"], "2026-02-10")

    def test_fallback_to_token_usage_key(self):
        result = self.dashboard.aggregate_token_usage(
            [{"token_usage": 300, "period_start": "2026-03-01", "period_end": "2026-03-05"}]
        )
        self.assertEqual(result["total_tokens_used"], 300)

    def test_sum_across_mixed_keys(self):
        result = self.dashboard.aggregate_token_usage(
            [
                {"total_tokens_used": 10, "period_start": "2026-01-05", "period_end": "2026-01-06"},
                {"token_count": 20, "period_start": "2026-01-01", "period_end": "2026-01-02"},
                {"token_usage": 30, "period_start": "2026-01-10", "period_end": "2026-01-12"},
            ]
        )
        self.assertEqual(result["total_tokens_used"], 60)
        self.assertEqual(result["period_start"], "2026-01-01")
        self.assertEqual(result["period_end"], "2026-01-12")

    def test_empty_date_strings_are_ignored(self):
        result = self.dashboard.aggregate_token_usage(
            [
                {"token_usage": 5, "period_start": "", "period_end": ""},
                {"token_usage": 6, "period_start": "2026-04-03", "period_end": "2026-04-04"},
                {"token_usage": 1, "period_start": None, "period_end": None},
            ]
        )
        self.assertEqual(result["total_tokens_used"], 12)
        self.assertEqual(result["period_start"], "2026-04-03")
        self.assertEqual(result["period_end"], "2026-04-04")

    def test_all_empty_dates_return_empty_period(self):
        result = self.dashboard.aggregate_token_usage(
            [{"token_usage": 5, "period_start": "", "period_end": ""}]
        )
        self.assertEqual(result["total_tokens_used"], 5)
        self.assertEqual(result["period_start"], "")
        self.assertEqual(result["period_end"], "")

    def test_non_numeric_token_values_are_tolerated(self):
        result = self.dashboard.aggregate_token_usage(
            [
                {"total_tokens_used": "abc", "token_count": "7",
                 "period_start": "2026-05-01", "period_end": "2026-05-02"},
                {"token_usage": "8"},
            ]
        )
        self.assertEqual(result["total_tokens_used"], 15)
        self.assertEqual(result["period_start"], "2026-05-01")
        self.assertEqual(result["period_end"], "2026-05-02")


if __name__ == "__main__":
    unittest.main()
