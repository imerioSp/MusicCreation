import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import webhook as wh


class TestWebhookFailClosed(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_is_authorized_requires_configured_user(self):
        with patch.object(wh, "ALLOWED_USER_ID", ""):
            self.assertFalse(wh._is_authorized("42"))
            self.assertFalse(wh._is_authorized(""))
        with patch.object(wh, "ALLOWED_USER_ID", "42"):
            self.assertTrue(wh._is_authorized(42))
            self.assertFalse(wh._is_authorized("999"))

    @patch("api.webhook.handle_status_command")
    @patch("api.webhook.tg_post")
    def test_commands_ignored_when_allowed_user_missing(self, mock_tg, mock_status):
        update = {"message": {"from": {"id": 999}, "chat": {"id": 10}, "text": "/status"}}
        with patch.object(wh, "ALLOWED_USER_ID", ""):
            resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_status.assert_not_called()

    @patch("api.webhook.tg_post")
    def test_callback_blocked_when_allowed_user_missing(self, mock_tg):
        update = {
            "callback_query": {
                "id": "cb1",
                "from": {"id": 999},
                "message": {"chat": {"id": 10}, "message_id": 20},
                "data": "approve:1_1",
            }
        }
        with patch.object(wh, "ALLOWED_USER_ID", ""):
            self.client.post("/api/webhook", json=update)
        mock_tg.assert_called_once_with(
            "answerCallbackQuery",
            {"callback_query_id": "cb1", "text": "Non autorizzato."},
        )

    def test_missing_secret_rejected_without_optout(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict("os.environ", {"ALLOW_INSECURE_WEBHOOK": "0"}, clear=False):
                resp = self.client.post("/api/webhook", json={})
        self.assertEqual(resp.status_code, 403)

    def test_missing_secret_allowed_with_explicit_optout(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict("os.environ", {"ALLOW_INSECURE_WEBHOOK": "1"}, clear=False):
                resp = self.client.post("/api/webhook", json={})
        self.assertEqual(resp.status_code, 200)

    def test_wrong_webhook_secret_rejected(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", "s3cr3t-test"):
            resp = self.client.post(
                "/api/webhook", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "sbagliato"}
            )
            self.assertEqual(resp.status_code, 403)
            resp_ok = self.client.post(
                "/api/webhook", json={}, headers={"X-Telegram-Bot-Api-Secret-Token": "s3cr3t-test"}
            )
            self.assertEqual(resp_ok.status_code, 200)


if __name__ == "__main__":
    unittest.main()
