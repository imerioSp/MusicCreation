import os
import unittest
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"
os.environ["OPENCODE_LLM_ROUTER"] = "0"
os.environ["FREE_AI_ROUTER_ENABLED"] = "0"

import gmail_digest as gd


class TestGmailDigestResilience(unittest.TestCase):
    @patch("gmail_digest.time.sleep")
    @patch("gmail_digest.requests.post")
    def test_post_telegram_resilient_retries_on_connection_reset_error(self, mock_post, _sleep):
        mock_ok = MagicMock(status_code=200)
        mock_ok.raise_for_status.return_value = None
        mock_ok.json.return_value = {"ok": True}

        mock_post.side_effect = [
            ConnectionResetError(104, "Connection reset by peer"),
            mock_ok,
        ]
        with patch.dict(os.environ, {"TELEGRAM_TOKEN": "123:ABC"}):
            res = gd._post_telegram_resilient("sendMessage", {"chat_id": "1", "text": "Digest ok"}, retries=3)
        self.assertTrue(res.get("ok"))
        self.assertEqual(mock_post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
