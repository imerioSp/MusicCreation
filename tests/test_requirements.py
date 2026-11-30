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


class TestBabelRequirement(unittest.TestCase):
    def test_babel_is_declared(self):
        babel_lines = _lines_for_package("babel")
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

    def test_babel_keeps_only_lower_bound(self):
        babel_lines = _lines_for_package("babel")
        self.assertEqual(len(babel_lines), 1, "Babel deve essere dichiarato una sola volta")

        requirement = babel_lines[0].replace(" ", "")
        self.assertIn(">=2.14.0", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "La scelta B prevede solo il lower bound Babel>=2.14.0, senza upper bound",
        )


class TestGoogleApiClientRequirement(unittest.TestCase):
    def test_google_api_python_client_is_declared(self):
        lines = _lines_for_package("google-api-python-client")
        self.assertEqual(len(lines), 1, "google-api-python-client deve essere dichiarato una sola volta")

    def test_google_api_python_client_keeps_only_lower_bound(self):
        lines = _lines_for_package("google-api-python-client")
        self.assertEqual(len(lines), 1, "google-api-python-client deve essere dichiarato una sola volta")

        requirement = lines[0].replace(" ", "")
        self.assertIn(">=2.202.0", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "Deve restare solo il lower bound google-api-python-client>=2.202.0",
        )


class TestGoogleAuthRequirement(unittest.TestCase):
    def test_google_auth_is_declared(self):
        lines = _lines_for_package("google-auth")
        self.assertEqual(len(lines), 1, "google-auth deve essere dichiarato una sola volta")

    def test_google_auth_keeps_only_lower_bound(self):
        lines = _lines_for_package("google-auth")
        self.assertEqual(len(lines), 1, "google-auth deve essere dichiarato una sola volta")

        requirement = lines[0].replace(" ", "")
        self.assertIn(">=2.63.1", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "Deve restare solo il lower bound google-auth>=2.63.1",
        )


class TestNumpyRequirement(unittest.TestCase):
    def test_numpy_is_declared(self):
        numpy_lines = _lines_for_package("numpy")
        self.assertEqual(len(numpy_lines), 1, "NumPy deve essere dichiarato una sola volta")

    def test_numpy_keeps_only_lower_bound(self):
        numpy_lines = _lines_for_package("numpy")
        self.assertEqual(len(numpy_lines), 1, "NumPy deve essere dichiarato una sola volta")

        requirement = numpy_lines[0].replace(" ", "")
        self.assertIn(">=2.5.5", requirement)
        self.assertNotIn(",", requirement, "Non devono esserci vincoli aggiuntivi/upper bound")
        self.assertNotRegex(
            requirement,
            r"(?:<|==|~=|!=)",
            "La scelta B prevede solo il lower bound numpy>=2.5.5, senza upper bound",
        )


if __name__ == "__main__":
    unittest.main()
