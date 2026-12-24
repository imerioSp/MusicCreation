import unittest
from pathlib import Path

import rules_validator


class TestCodeRules(unittest.TestCase):
    def test_repository_complies_with_rules_md(self):
        repo_root = Path(__file__).resolve().parents[1]
        violations = rules_validator.validate_repository(repo_root)
        self.assertEqual(violations, [], f"Violazioni RULES.md rilevate: {violations}")


if __name__ == "__main__":
    unittest.main()
