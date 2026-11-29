import importlib
import os
import unittest
from unittest.mock import patch


class TestMainImportWithoutGoogleKey(unittest.TestCase):
    def test_importing_main_does_not_require_google_api_key(self):
        original_env = os.environ.copy()
        env_clean = {k: v for k, v in original_env.items() if k != "GOOGLE_API_KEY"}
        try:
            with patch.dict(os.environ, env_clean, clear=True):
                mod = importlib.reload(importlib.import_module("main"))
                self.assertTrue(hasattr(mod, "_upload_single_video"))
                self.assertIsNone(mod.client)
        finally:
            with patch.dict(os.environ, original_env, clear=True):
                importlib.reload(importlib.import_module("main"))


if __name__ == "__main__":
    unittest.main()
