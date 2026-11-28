import unittest

from tests.support._test_env import install_test_env

install_test_env()

import main
import smart_scheduler as ss


class TestMarketMatching(unittest.TestCase):
    def test_lang_code_known_markets(self):
        cases = {
            "Italian": "it", "English": "en", "Czech": "cs", "Czech / Italian": "it",
            "German": "de", "Spanish": "es", "french": "fr", "Romanian": "ro", "": "it",
        }
        for market, code in cases.items():
            with self.subTest(market=market):
                self.assertEqual(main._resolve_lang_code(market), code)

    def test_lang_code_no_substring_false_positives(self):
        self.assertEqual(main._resolve_lang_code("British English"), "en")
        self.assertNotEqual(main._resolve_lang_code("Japanese"), "es")
        self.assertNotEqual(main._resolve_lang_code("Portuguese"), "es")

    def test_timezone_no_substring_false_positives(self):
        self.assertEqual(str(ss.resolve_timezone("Italian")), "Europe/Rome")
        self.assertEqual(str(ss.resolve_timezone("Czech")), "Europe/Prague")
        self.assertEqual(str(ss.resolve_timezone("British English")), "America/New_York")
        self.assertEqual(str(ss.resolve_timezone("UK")), "Europe/London")
        self.assertNotEqual(str(ss.resolve_timezone("Portuguese")), "Europe/Madrid")


if __name__ == "__main__":
    unittest.main()
