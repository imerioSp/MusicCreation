import re
import unittest
from pathlib import Path

REQUIREMENTS_PATH = Path(__file__).resolve().parents[1] / "requirements.txt"


def _requirement_lines():
    lines = []
    for raw_line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


class TestBabelRequirement(unittest.TestCase):
    def test_babel_is_declared(self):
        babel_lines = [
            line for line in _requirement_lines()
            if re.match(r"^babel(?:\[[^\]]+\])?\s*(?:[<>=!~]|$)", line, re.IGNORECASE)
        ]
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

    def test_babel_keeps_only_lower_bound(self):
        babel_lines = [
            line for line in _requirement_lines()
            if re.match(r"^babel(?:\[[^\]]+\])?\s*(?:[<>=!~]|$)", line, re.IGNORECASE)
        ]
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

        requirement = babel_lines[0].replace(" ", "")
        self.assertIn(">=2.14.0", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "La scelta B prevede solo il lower bound Babel>=2.14.0, senza upper bound",
        )


if __name__ == "__main__":
    unittest.main()
