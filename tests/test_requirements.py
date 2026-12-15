import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assert_only_lower_bound("babel", "2.19.0")


class TestNumpyRequirement(_OnlyLowerBoundMixin, unittest.TestCase):
    def test_numpy_is_declared(self):
        numpy_lines = _lines_for_package("numpy")
        self.assertEqual(len(numpy_lines), 1, "NumPy deve essere dichiarato una sola volta")

    def test_numpy_keeps_only_lower_bound(self):
        self.assert_only_lower_bound("numpy", "2.5.5")


class TestDependabotBumps(_OnlyLowerBoundMixin, unittest.TestCase):
    """La guardia deve accettare i bump Dependabot (solo lower bound più alto) e rifiutare gli upper bound."""

    def _assert_on_requirements(self, package, minimum, line):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requirements.txt"
            path.write_text(line + "\n", encoding="utf-8")
            with mock.patch.object(sys.modules[__name__], "REQUIREMENTS_PATH", path):
                self.assert_only_lower_bound(package, minimum)

    def test_babel_bump_is_accepted(self):
        self._assert_on_requirements("babel", "2.14.0", "Babel>=2.19.0")

    def test_numpy_bump_is_accepted(self):
        self._assert_on_requirements("numpy", "2.5.5", "numpy>=2.6.0")

    def test_upper_bound_is_rejected(self):
        with self.assertRaises(AssertionError):
            self._assert_on_requirements("babel", "2.14.0", "Babel>=2.19.0,<3")


if __name__ == "__main__":
    unittest.main()
