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


def _lines_for_package(package):
    pattern = rf"^{re.escape(package)}(?:\[[^\]]+\])?\s*(?:[<>=!~]|$)"
    return [line for line in _requirement_lines() if re.match(pattern, line, re.IGNORECASE)]


def _version_tuple(version):
    return tuple(int(part) for part in version.split("."))


class _OnlyLowerBoundMixin:
    def assert_only_lower_bound(self, package, minimum):
        package_lines = _lines_for_package(package)
        self.assertEqual(len(package_lines), 1, f"{package} deve essere dichiarato una sola volta")

        requirement = package_lines[0].replace(" ", "")
        match = re.fullmatch(
            rf"{re.escape(package)}(?:\[[^\]]+\])?>=(\d+(?:\.\d+)*)",
            requirement,
            re.IGNORECASE,
        )
        self.assertIsNotNone(
            match,
            f"{package} deve avere solo il lower bound (>={minimum}), senza upper bound: {requirement}",
        )

        declared = _version_tuple(match.group(1))
        expected = _version_tuple(minimum)
        size = max(len(declared), len(expected))
        declared += (0,) * (size - len(declared))
        expected += (0,) * (size - len(expected))
        self.assertGreaterEqual(
            declared,
            expected,
            f"{package} non deve scendere sotto {minimum}: {requirement}",
        )


class TestBabelRequirement(_OnlyLowerBoundMixin, unittest.TestCase):
    def test_babel_is_declared(self):
        babel_lines = _lines_for_package("babel")
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

    def test_babel_keeps_only_lower_bound(self):
        self.assert_only_lower_bound("babel", "2.14.0")


class TestNumpyRequirement(_OnlyLowerBoundMixin, unittest.TestCase):
    def test_numpy_is_declared(self):
        numpy_lines = _lines_for_package("numpy")
        self.assertEqual(len(numpy_lines), 1, "NumPy deve essere dichiarato una sola volta")

    def test_numpy_keeps_only_lower_bound(self):
        self.assert_only_lower_bound("numpy", "2.5.5")


if __name__ == "__main__":
    unittest.main()
