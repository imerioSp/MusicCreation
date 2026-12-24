import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import weekly_pulse as wp


class TestWeeklyPulse(unittest.TestCase):
    def test_build_weekly_pulse_aggregates_metrics_and_escapes_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            h_file = os.path.join(tmp, "history.json")
            pm_file = os.path.join(tmp, "prompts.json")
            sub_file = os.path.join(tmp, "subscriptions.json")
            cur_file = os.path.join(tmp, "curators.json")

            with open(h_file, "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "title": "Enrico Papi <Funk> & Co",
                        "channel": "Channel B",
                        "yt_stats": {"views": 4200, "score": 310.5},
                    }
                ], f)
            with open(pm_file, "w", encoding="utf-8") as f:
                json.dump({"version": 3, "previous_snapshot": {"version": 2}}, f)
            with open(sub_file, "w", encoding="utf-8") as f:
                json.dump([
                    {"status": "active", "service": "TIM Fibra", "amount_eur": 39.9, "frequency": "monthly", "next_renewal_date": "2026-12-09"}
                ], f)
            with open(cur_file, "w", encoding="utf-8") as f:
                json.dump([
                    {"reply_outcome": "positive_added"},
                    {"reply_outcome": "paid_pitch_scam"},
                ], f)

            with patch.object(wp, "HISTORY_FILE", h_file), \
                 patch.object(wp, "PROMPTS_FILE", pm_file), \
                 patch.object(wp, "SUBSCRIPTIONS_FILE", sub_file), \
                 patch.object(wp, "CURATORS_HISTORY_FILE", cur_file):
                out = wp.build_weekly_pulse_html()

            self.assertIn("Weekly Creator Pulse", out)
            self.assertIn("Enrico Papi &lt;Funk&gt; &amp; Co", out)
            self.assertIn("v3", out)
            self.assertIn("39.90 €/mese", out)
            self.assertIn("1 positivi/asset, 1 rifiuti/pay-to-play", out)

    def test_build_weekly_pulse_tolerates_corrupt_state_and_string_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            h_file = os.path.join(tmp, "history.json")
            sub_file = os.path.join(tmp, "subscriptions.json")
            with open(h_file, "w", encoding="utf-8") as f:
                json.dump([
                    {"title": "Brano", "channel": "channel_a", "yt_stats": {"views": "4200", "score": "310.5"}},
                    {"title": "Senza stats"},
                ], f)
            # Stato corrotto: un dict al posto di una lista non deve rompere il pulse.
            with open(sub_file, "w", encoding="utf-8") as f:
                json.dump({"non": "una lista"}, f)

            with patch.object(wp, "HISTORY_FILE", h_file), \
                 patch.object(wp, "SUBSCRIPTIONS_FILE", sub_file):
                out = wp.build_weekly_pulse_html()

            self.assertIn("4200 views", out)
            self.assertIn("Abbonamenti Attivi (0)", out)

    def test_build_weekly_pulse_tolerates_non_numeric_ai_costs(self):
        with tempfile.TemporaryDirectory() as tmp:
            ai_file = os.path.join(tmp, "ai_usage_log.json")
            with open(ai_file, "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "cost_eur": ["non", "numerico"],
                        "cost_usd": {"x": 1},
                        "total_tokens": {"y": 2},
                    }
                ], f)

            with patch.object(wp, "AI_USAGE_LOG_FILE", ai_file):
                out = wp.build_weekly_pulse_html()

            self.assertIn("Consumi AI (7gg)", out)


if __name__ == "__main__":
    unittest.main()
