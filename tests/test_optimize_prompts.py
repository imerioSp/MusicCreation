import unittest

from tests.support._test_env import install_test_env

install_test_env()

import optimize_prompts as op


class TestOptimizePrompts(unittest.TestCase):
    def test_compute_normalized_score(self):
        fast = op.compute_normalized_score({"views": 1000, "likes": 100, "comments": 10}, days_online=2)
        slow = op.compute_normalized_score({"views": 1000, "likes": 10, "comments": 0}, days_online=20)
        self.assertGreater(fast, slow)

    def test_sanitize_rules_guardrails(self):
        rules = ["  regola   1  ", "a" * 300, "", "regola 3", "regola 4"]
        cleaned = op.sanitize_rules(rules, max_items=3, max_len=160)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0], "regola 1")
        self.assertEqual(len(cleaned[1]), 160)

    def test_check_rollback_triggers_when_performance_drops(self):
        history = [
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
        ]
        prompts = {"version": 2, "previous_snapshot": {"version": 1}}
        should_rb, reason = op.check_rollback(history, prompts)
        self.assertTrue(should_rb)
        self.assertIn("v2", reason)



    def test_check_rollback_ignores_legacy_records_without_score(self):
        history = [
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 500}},  # record legacy senza score
            {"prompt_version": 2, "yt_stats": None},
        ]
        prompts = {"version": 2, "previous_snapshot": {"version": 1}}
        should_rb, reason = op.check_rollback(history, prompts)
        self.assertTrue(should_rb)
        self.assertIn("v2", reason)

    def test_check_rollback_tolerates_malformed_legacy_values(self):
        history = [
            {"prompt_version": "1", "yt_stats": {"views": "1000", "score": "100.0"}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 1, "yt_stats": {"views": 1000, "score": 100.0}},
            {"prompt_version": 2, "yt_stats": {"views": "200", "score": "30.0"}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": 200, "score": 30.0}},
            {"prompt_version": 2, "yt_stats": {"views": "n/a", "score": "n/a"}},
            {"prompt_version": 2, "yt_stats": "corrotto"},
            "record-non-dict",
        ]
        prompts = {"version": "2", "previous_snapshot": {"version": "1"}}
        should_rb, reason = op.check_rollback(history, prompts)
        self.assertTrue(should_rb)
        self.assertIn("v2", reason)
        self.assertIn("v1", reason)

    def test_check_rollback_handles_invalid_previous_snapshot(self):
        self.assertEqual(op.check_rollback([], {"version": 2, "previous_snapshot": "bad"}), (False, ""))
        self.assertEqual(op.check_rollback([], {"version": 2, "previous_snapshot": {}}), (False, ""))
        self.assertEqual(op.check_rollback([], {"version": 2}), (False, ""))

    def test_scored_history_skips_malformed_legacy_records(self):
        history = [
            {"title": "ok", "yt_stats": {"views": 100, "score": 5}},
            {"title": "no-score", "yt_stats": {"views": 100}},
            {"title": "none", "yt_stats": None},
            {"title": "zero", "yt_stats": {"views": 0, "score": 9}},
            "bad",
        ]
        self.assertEqual([h["title"] for h in op._scored_history(history)], ["ok"])

    def test_prompts_json_integrity(self):
        data = op.load_json("prompts.json", {})
        for key in ("channel_b", "channel_a", "traduzioni"):
            self.assertIn(key, data.get("songwriting", {}))
            self.assertTrue(len(data["songwriting"][key]["learned_guidelines"]) >= 2)
        self.assertIn("cover_art", data)
        self.assertIn("ideas", data)

    def test_compact_history_strips_old_rejected(self):
        history = [
            {"id": "1000000000_1", "status": "rejected", "title": "Old", "prompt": "long", "summary": "long"},
            {"id": "1000000000_2", "status": "approved", "title": "Keep", "prompt": "keep", "summary": "keep"},
        ]
        n = op.compact_history(history, max_age_days=45)
        self.assertEqual(n, 1)
        self.assertNotIn("prompt", history[0])
        self.assertIn("prompt", history[1])

if __name__ == "__main__":
    unittest.main()
