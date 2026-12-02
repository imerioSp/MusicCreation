import importlib
import os
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
APPLY_DRIVE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "apply_drive_social.yml"


def _reload_main(env):
    """Ricarica main con l'ambiente dato e restituisce (client, helper_upload)."""
    with patch.dict(os.environ, env, clear=True):
        mod = importlib.reload(importlib.import_module("main"))
        return mod.client, hasattr(mod, "_upload_single_video")


class TestMainImportWithoutGoogleKey(unittest.TestCase):
    def setUp(self):
        self._original_env = os.environ.copy()

    def tearDown(self):
        with patch.dict(os.environ, self._original_env, clear=True):
            importlib.reload(importlib.import_module("main"))

    def test_importing_main_does_not_require_google_api_key(self):
        env_clean = {k: v for k, v in os.environ.items() if k != "GOOGLE_API_KEY"}
        client, has_upload_helper = _reload_main(env_clean)
        self.assertTrue(has_upload_helper)
        self.assertIsNone(client)

    def test_main_builds_client_when_google_api_key_is_present(self):
        sentinel = object()
        with patch("google.genai.Client", return_value=sentinel) as mock_client:
            env = dict(os.environ, GOOGLE_API_KEY="test-key")
            client, has_upload_helper = _reload_main(env)
            self.assertTrue(has_upload_helper)
            self.assertIs(client, sentinel)
            mock_client.assert_called_once_with(api_key="test-key", http_options={"api_version": "v1beta"})


class TestApplyDriveSocialKeepsGoogleApiKey(unittest.TestCase):
    """Opzione A: il workflow continua a passare GOOGLE_API_KEY."""

    def test_workflow_passes_google_api_key_secret(self):
        content = APPLY_DRIVE_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "GOOGLE_API_KEY: ${{ secrets.GOOGLE_API_KEY }}",
            content,
            "apply_drive_social.yml deve continuare a esporre GOOGLE_API_KEY "
            "per restare coerente con gli altri workflow.",
        )


if __name__ == "__main__":
    unittest.main()
