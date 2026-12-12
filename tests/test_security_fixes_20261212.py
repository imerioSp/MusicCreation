"""Regressioni di sicurezza IME-7 (residui dopo #104/#109).

Copre:
- SSRF Drive: differenza di parsing tra urlparse e requests, redirect fuori allowlist,
  normalizzazione del drive_direct_url preso dalle proposte.
- Auth OpenCode: fail-closed anche con ALLOWED_USER_ID vuoto o con spazi.
- Secret webhook: l'opt-out insicuro non vale su Vercel production/preview.
"""
import os
import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import drive_social_apply as dsa
import vercel_bot.api.opencode_commands as oc
from api import webhook as wh


class TestDriveSsrf(unittest.TestCase):
    def test_allowed_url_rejects_parser_differential(self):
        # urlparse legge l'hostname come Drive, ma requests/urllib3 connette evil.com.
        self.assertFalse(dsa._is_allowed_drive_url(
            "https://evil.com\\@drive.usercontent.google.com/x"
        ))
        self.assertFalse(dsa._is_allowed_drive_url(
            "https://drive.usercontent.google.com\\@evil.com/x"
        ))

    def test_allowed_url_rejects_http_userinfo_and_custom_port(self):
        self.assertFalse(dsa._is_allowed_drive_url("http://drive.google.com/file/d/X.json"))
        self.assertFalse(dsa._is_allowed_drive_url("https://user:pass@drive.google.com/file/d/X"))
        self.assertFalse(dsa._is_allowed_drive_url("https://drive.google.com:8443/file/d/X"))
        self.assertFalse(dsa._is_allowed_drive_url("https://evil.example.com/file/d/X"))

    def test_allowed_url_accepts_canonical_drive_url(self):
        self.assertTrue(dsa._is_allowed_drive_url(
            "https://drive.usercontent.google.com/download?id=DRIVEFILE12345&export=download&confirm=t"
        ))
        self.assertTrue(dsa._is_allowed_drive_url("https://drive.google.com/file/d/DRIVEFILE12345/view"))

    @patch("requests.get")
    @patch("requests.head")
    def test_verify_blocks_redirect_outside_allowlist(self, mock_head, mock_get):
        mock_head.return_value.status_code = 302
        mock_head.return_value.headers = {"Location": "https://evil.example.com/payload"}
        ok, info = dsa._verify_drive_link("https://drive.google.com/file/d/DRIVEFILE12345/view")
        self.assertFalse(ok)
        self.assertIn("allowlist", info.lower())
        mock_get.assert_not_called()

    @patch("drive_social_apply._publish_on_buffer", return_value={"instagram": "OK: postato"})
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_drive_direct_url_is_normalized(self, mock_load, mock_save, mock_verify, mock_publish):
        mock_load.side_effect = [
            [{
                "id": "p1",
                "dedup_key": "dk1",
                "title": "Test Video",
                "status": "pending",
                "eligible_platforms": ["instagram"],
                "drive_direct_url": "https://drive.google.com/file/d/DRIVEFILE12345/view",
            }],
            {"posts": []},
        ]
        dsa.apply_proposal("p1", mode="social")
        called_link = mock_verify.call_args.args[0]
        self.assertEqual(
            called_link,
            "https://drive.usercontent.google.com/download?id=DRIVEFILE12345&export=download&confirm=t",
        )


class TestOpencodeAuth(unittest.TestCase):
    def _msg(self):
        return {
            "from": {"id": 42},
            "chat": {"id": 10},
            "text": "fai qualcosa",
            "reply_to_message": {"text": "proposta oc_20261205_1 scegli", "from": {"is_bot": True}},
        }

    def test_denies_empty_or_whitespace_allowed_user(self):
        tg = lambda *a, **k: None
        for allowed in ("", "   "):
            with self.subTest(allowed=allowed):
                self.assertFalse(oc.handle_opencode_reply_message(
                    self._msg(), "o", "r", {}, tg, allowed_user_id=allowed
                ))

    @patch.object(oc, "_apply_decision_and_dispatch", return_value=(None, False, 0))
    def test_accepts_allowed_user_with_surrounding_spaces(self, mock_dispatch):
        tg = lambda *a, **k: None
        handled = oc.handle_opencode_reply_message(
            self._msg(), "o", "r", {}, tg, allowed_user_id=" 42 "
        )
        self.assertTrue(handled)
        mock_dispatch.assert_called_once()


class TestWebhookSecretOnVercel(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def _post(self):
        return self.client.post("/api/webhook", json={})

    def _env(self, **extra):
        base = {
            "ALLOW_INSECURE_WEBHOOK": "",
            "ALLOW_INSECURE_TELEGRAM_WEBHOOK": "",
        }
        base.update(extra)
        return patch.dict(os.environ, base, clear=False)

    def test_production_ignores_insecure_optout(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with self._env(VERCEL_ENV="production", ALLOW_INSECURE_WEBHOOK="1",
                           ALLOW_INSECURE_TELEGRAM_WEBHOOK="1"):
                self.assertEqual(self._post().status_code, 403)

    def test_preview_ignores_insecure_optout(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with self._env(VERCEL_ENV="preview", ALLOW_INSECURE_WEBHOOK="1",
                           ALLOW_INSECURE_TELEGRAM_WEBHOOK="1"):
                self.assertEqual(self._post().status_code, 403)

    def test_local_dev_allows_explicit_optout(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with self._env(VERCEL_ENV="development", ALLOW_INSECURE_TELEGRAM_WEBHOOK="1"):
                self.assertEqual(self._post().status_code, 200)

    def test_missing_secret_without_optout_is_forbidden(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with self._env(VERCEL_ENV=""):
                self.assertEqual(self._post().status_code, 403)


if __name__ == "__main__":
    unittest.main()
