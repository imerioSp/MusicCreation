"""Verifica che il webhook Vercel si importi senza la radice del repository.

Il deployment Vercel ha root ``vercel_bot/``: se il codice importa un modulo
della radice, in produzione fallisce con ModuleNotFoundError anche se pytest
(che ha la radice nel sys.path) passa.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

VERCEL_BOT_DIR = Path(__file__).resolve().parents[1] / "vercel_bot"


class TestVercelIsolatedImport(unittest.TestCase):
    def test_webhook_imports_with_only_vercel_bot_on_path(self):
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(VERCEL_BOT_DIR),
            "TESTING": "1",
            "YT_OAUTH_STATE_SECRET": "test-state-secret",
            "YT_CLIENT_ID": "cid",
            "YT_CLIENT_SECRET": "csec",
            "ALLOW_INSECURE_WEBHOOK": "1",
            "TELEGRAM_TOKEN": "123:test",
            "TELEGRAM_CHAT_ID": "1",
            "GOOGLE_API_KEY": "test-key",
            "GMAIL_CLIENT_ID": "gid",
            "GMAIL_CLIENT_SECRET": "gsec",
        }
        proc = subprocess.run(
            [sys.executable, "-c", "import api.webhook_youtube_auth as y; print(len(y.GMAIL_TARGETS))"],
            cwd=VERCEL_BOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        self.assertEqual(proc.stdout.strip(), "4")


if __name__ == "__main__":
    unittest.main()
