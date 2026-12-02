"""Test per l'helper Telegram condiviso ``core_utils.send_telegram_resilient``.

Verificano invio, troncamento, fallback HTML e che gli entrypoint duplicati
usino tutti la stessa implementazione.
"""
import os
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import core_utils as cu
import drive_social_apply
import scheduled_posts_apply
import send_comment_reply
import social_apply
import weekly_pulse


class TestSendTelegramResilient(unittest.TestCase):
    def test_skips_when_credentials_missing(self):
        with patch("requests.post") as mock_post:
            self.assertFalse(cu.send_telegram_resilient("ciao", token="", chat_id="123"))
            self.assertFalse(cu.send_telegram_resilient("ciao", token="tok", chat_id=""))
            self.assertFalse(cu.send_telegram_resilient("ciao", token="", chat_id=""))
        mock_post.assert_not_called()

    def test_sends_html_and_truncates_text(self):
        resp = MagicMock(ok=True)
        with patch("requests.post", return_value=resp) as mock_post:
            ok = cu.send_telegram_resilient("x" * 50, token="tok", chat_id="42", max_chars=10)
        self.assertTrue(ok)
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["chat_id"], "42")
        self.assertEqual(payload["text"], "x" * 10)
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertTrue(payload["disable_web_page_preview"])

    def test_reads_credentials_from_environment(self):
        resp = MagicMock(ok=True)
        with patch.dict(os.environ, {"TELEGRAM_TOKEN": "env-tok", "TELEGRAM_CHAT_ID": "777"}):
            with patch("requests.post", return_value=resp) as mock_post:
                self.assertTrue(cu.send_telegram_resilient("ciao"))
        self.assertIn("botenv-tok", mock_post.call_args.args[0])
        self.assertEqual(mock_post.call_args.kwargs["json"]["chat_id"], "777")

    def test_falls_back_without_parse_mode_on_html_failure(self):
        failed = MagicMock(ok=False)
        retried = MagicMock(ok=True)
        with patch("requests.post", side_effect=[failed, retried]) as mock_post:
            ok = cu.send_telegram_resilient("ciao", token="tok", chat_id="42")
        self.assertTrue(ok)
        self.assertEqual(mock_post.call_count, 2)
        self.assertIn("parse_mode", mock_post.call_args_list[0].kwargs["json"])
        self.assertNotIn("parse_mode", mock_post.call_args_list[1].kwargs["json"])

    def test_returns_false_on_network_error(self):
        with patch("requests.post", side_effect=RuntimeError("boom")):
            self.assertFalse(cu.send_telegram_resilient("ciao", token="tok", chat_id="42"))

    def test_reply_markup_is_forwarded(self):
        resp = MagicMock(ok=True)
        markup = {"inline_keyboard": [[{"text": "OK", "callback_data": "x"}]]}
        with patch("requests.post", return_value=resp) as mock_post:
            cu.send_telegram_resilient("ciao", reply_markup=markup, token="tok", chat_id="42")
        self.assertEqual(mock_post.call_args.kwargs["json"]["reply_markup"], markup)


class TestModulesUseSharedTelegramHelper(unittest.TestCase):
    def test_entrypoints_reuse_core_utils_helper(self):
        for module in (
            social_apply,
            scheduled_posts_apply,
            send_comment_reply,
            drive_social_apply,
            weekly_pulse,
        ):
            with self.subTest(module=module.__name__):
                self.assertIs(module.send_telegram_resilient, cu.send_telegram_resilient)

    def test_weekly_pulse_delegates_to_shared_helper(self):
        with patch.object(weekly_pulse, "send_telegram_resilient", return_value=True) as mock_send:
            self.assertTrue(weekly_pulse.send_weekly_pulse_telegram("pulse"))
        mock_send.assert_called_once_with("pulse", log_prefix="WeeklyPulse")


if __name__ == "__main__":
    unittest.main()
