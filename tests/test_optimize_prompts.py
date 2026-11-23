import os
import unittest

os.environ.setdefault("GOOGLE_API_KEY", "test-key")

import optimize_prompts as op


class TestOptimizePrompts(unittest.TestCase):
    def test_compute_score(self):
        score = op.compute_score({"views": 1000, "likes": 50, "comments": 10})
        self.assertEqual(score, 1000 + 1000 + 500)

    def test_sanitize_rules_guardrails(self):
        rules = ["  regola   1  ", "a" * 300, "", "regola 3", "regola 4"]
        cleaned = op.sanitize_rules(rules, max_items=3, max_len=160)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0], "regola 1")
        self.assertEqual(len(cleaned[1]), 160)


if __name__ == "__main__":
    unittest.main()
