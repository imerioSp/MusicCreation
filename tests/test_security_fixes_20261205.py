import os
import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env
install_test_env()
ensure_vercel_bot_on_path()

import vercel_bot.api.opencode_commands as oc
import drive_social_apply as dsa


class TestSecurityFixes(unittest.TestCase):
    def test_drive_normalize_rejects_hostile_url(self):
        self.assertEqual(dsa._normalize_drive_download_url("https://evil.example.com/file?id=DRIVEFILE12345"), "")
        # allowed host + valid id (normalizza sempre a https download)
        out = dsa._normalize_drive_download_url("http://drive.google.com/file/d/DRIVEFILE12345/view")
        self.assertIn("https://drive.usercontent.google.com/download", out)
        out = dsa._normalize_drive_download_url("https://drive.google.com/file/d/DRIVEFILE12345/view")
        self.assertIn("drive.usercontent.google.com/download", out)
        self.assertIn("id=DRIVEFILE12345", out)

    def test_drive_verify_rejects_hostile_url(self):
        ok, info = dsa._verify_drive_link("https://evil.example.com/download?id=DRIVEFILE12345")
        self.assertFalse(ok)
        self.assertIn("non consentito", info.lower())

    def test_opencode_reply_denies_when_allowed_user_missing(self):
        msg = {
            "from": {"id": 42},
            "chat": {"id": 10},
            "text": "fai qualcosa",
            "reply_to_message": {"text": "[OCWIZ:OCW_20261205_1] scegli", "from": {"is_bot": True}},
        }
        tg = lambda *a, **k: None
        handled = oc.handle_opencode_reply_message(msg, "o", "r", {}, tg, allowed_user_id="")
        self.assertFalse(handled)

    def test_webhook_preview_without_secret_is_forbidden(self):
        # import fresh module state
        from api import webhook as wh
        wh.TELEGRAM_WEBHOOK_SECRET = ""
        wh.ALLOWED_USER_ID = "42"
        client = wh.app.test_client()
        # Secret assente e opt-out non attivo: fail-closed a prescindere dall'ambiente.
        with patch.dict(os.environ, {"VERCEL_ENV": "preview", "ALLOW_INSECURE_WEBHOOK": "0"}, clear=False):
            resp = client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/status"}})
        self.assertEqual(resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
