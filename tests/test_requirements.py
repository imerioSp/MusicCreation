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


def _matching_requirement(name):
    pattern = rf"^{re.escape(name)}(?:\[[^\]]+\])?\s*(?:[<>=!~]|$)"
    return [
        line for line in _requirement_lines()
        if re.match(pattern, line, re.IGNORECASE)
    ]


class TestBabelRequirement(unittest.TestCase):
    def test_babel_is_declared(self):
        self.assertEqual(len(_matching_requirement("Babel")), 1, "Babel deve essere dichiarato una sola volta")

    def test_babel_keeps_only_lower_bound(self):
        babel_lines = _matching_requirement("Babel")
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

        requirement = babel_lines[0].replace(" ", "")
        self.assertIn(">=2.14.0", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "La scelta B prevede solo il lower bound Babel>=2.14.0, senza upper bound",
        )


class TestMoviepyRequirement(unittest.TestCase):
    def test_moviepy_lower_bound_is_2_2_1(self):
        moviepy_lines = _matching_requirement("moviepy")
        self.assertEqual(len(moviepy_lines), 1, "moviepy deve essere dichiarato una sola volta")
        requirement = moviepy_lines[0].replace(" ", "")
        self.assertIn(">=2.2.1", requirement)


if __name__ == "__main__":
    unittest.main()
