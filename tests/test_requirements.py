import re
import unittest
from pathlib import Path

REQUIREMENTS_PATH = Path(__file__).resolve().parents[1] / "requirements.txt"

LOWER_BOUND_REQUIREMENTS = {
    "babel": ">=2.14.0",
    "numpy": ">=2.5.5",
}


def _requirement_lines():
    lines = []
    for raw_line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def _lines_for_package(package):
    pattern = rf"^{re.escape(package)}(?:\[[^\]]+\])?\s*(?:[<>=!~]|$)"
    return [line for line in _requirement_lines() if re.match(pattern, line, re.IGNORECASE)]


class TestLowerBoundRequirements(unittest.TestCase):
    def test_packages_are_declared_once(self):
        for package in LOWER_BOUND_REQUIREMENTS:
            with self.subTest(package=package):
                lines = _lines_for_package(package)
                self.assertEqual(len(lines), 1, f"{package} deve essere dichiarato una sola volta")

    def test_packages_keep_only_lower_bound(self):
        for package, expected in LOWER_BOUND_REQUIREMENTS.items():
            with self.subTest(package=package):
                lines = _lines_for_package(package)
                self.assertEqual(len(lines), 1, f"{package} deve essere dichiarato una sola volta")

                requirement = lines[0].replace(" ", "")
                self.assertIn(expected, requirement)
                self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
                self.assertNotRegex(
                    requirement,
                    r"(?:<|==|~=|!=)",
                    f"La scelta B prevede solo il lower bound {package}{expected}, senza upper bound",
                )


if __name__ == "__main__":
    unittest.main()
