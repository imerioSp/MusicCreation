import importlib
import os
import unittest
from unittest.mock import patch


class TestMainImportWithoutGoogleKey(unittest.TestCase):
    def test_importing_main_does_not_require_google_api_key(self):
        env_clean = {k: v for k, v in os.environ.items() if k != "GOOGLE_API_KEY"}
        with patch.dict(os.environ, env_clean, clear=True):
            mod = importlib.import_module("main")
            importlib.reload(mod)
            self.assertTrue(hasattr(mod, "_upload_single_video"))


if __name__ == "__main__":
    unittest.main()
