import os
import sys
import unittest
from unittest.mock import patch

from tests.support import _test_env
from tests.support._test_env import (
    _DEFAULT_TEST_ENV,
    _setdefault_non_empty,
    ensure_vercel_bot_on_path,
    install_test_env,
)


class TestSetdefaultNonEmpty(unittest.TestCase):
    def test_sets_value_when_variable_is_absent(self):
        with patch.dict(os.environ, {}, clear=True):
            _setdefault_non_empty("CUSTOM_TEST_VAR", "fallback")
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "fallback")

    def test_sets_value_when_variable_is_empty(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["CUSTOM_TEST_VAR"] = ""
            _setdefault_non_empty("CUSTOM_TEST_VAR", "fallback")
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "fallback")

    def test_sets_value_when_variable_is_whitespace_only(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["CUSTOM_TEST_VAR"] = " \t\n "
            _setdefault_non_empty("CUSTOM_TEST_VAR", "fallback")
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "fallback")

    def test_preserves_existing_non_empty_value(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["CUSTOM_TEST_VAR"] = "already-set"
            _setdefault_non_empty("CUSTOM_TEST_VAR", "fallback")
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "already-set")


class TestTestEnvHelper(unittest.TestCase):
    def test_install_sets_all_defaults_without_overriding_existing_values(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["TELEGRAM_TOKEN"] = "custom-token"
            install_test_env()
            self.assertEqual(os.environ["TELEGRAM_TOKEN"], "custom-token")
            for key, value in _DEFAULT_TEST_ENV.items():
                if key == "TELEGRAM_TOKEN":
                    continue
                with self.subTest(key=key):
                    self.assertEqual(os.environ[key], value)

    def test_install_overrides_empty_env_values(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["TELEGRAM_TOKEN"] = ""
            os.environ["TELEGRAM_CHAT_ID"] = ""
            install_test_env()
            self.assertEqual(os.environ["TELEGRAM_TOKEN"], _DEFAULT_TEST_ENV["TELEGRAM_TOKEN"])
            self.assertEqual(os.environ["TELEGRAM_CHAT_ID"], _DEFAULT_TEST_ENV["TELEGRAM_CHAT_ID"])

    def test_install_overrides_whitespace_only_env_values(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["TELEGRAM_TOKEN"] = "   "
            install_test_env()
            self.assertEqual(os.environ["TELEGRAM_TOKEN"], _DEFAULT_TEST_ENV["TELEGRAM_TOKEN"])

    def test_install_accepts_extra_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            install_test_env({"CUSTOM_TEST_VAR": "custom"})
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "custom")
            self.assertEqual(os.environ["GITHUB_TOKEN"], "ghp_test")

    def test_install_overrides_empty_extra_values(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["CUSTOM_TEST_VAR"] = ""
            install_test_env({"CUSTOM_TEST_VAR": "custom"})
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "custom")

    def test_install_keeps_non_empty_extra_values(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ["CUSTOM_TEST_VAR"] = "already-set"
            install_test_env({"CUSTOM_TEST_VAR": "custom"})
            self.assertEqual(os.environ["CUSTOM_TEST_VAR"], "already-set")

    def test_ensure_vercel_bot_on_path_is_idempotent(self):
        vercel_path = str(_test_env.VERCEL_BOT_DIR)
        with patch.object(sys, "path", [p for p in sys.path if p != vercel_path]):
            ensure_vercel_bot_on_path()
            ensure_vercel_bot_on_path()
            matches = [p for p in sys.path if p == vercel_path]
            self.assertEqual(len(matches), 1)
            self.assertTrue(_test_env.VERCEL_BOT_DIR.is_dir())


if __name__ == "__main__":
    unittest.main()
