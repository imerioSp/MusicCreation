import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import generate_ideas as gi


class TestGenerateIdeas(unittest.TestCase):
    def test_parse_json_clean_and_markdown(self):
        raw = '```json\n[{"title": "Test Song", "genre": "Phonk"}]\n```'
        parsed = gi.parse_json_response(raw)
        self.assertEqual(parsed[0]["title"], "Test Song")

    def test_parse_json_with_intro_text(self):
        raw = 'Ecco le 3 idee richieste:\n[{"title": "A"}, {"title": "B"}]\nSpero vadano bene!'
        parsed = gi.parse_json_response(raw)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[1]["title"], "B")

    def test_retry_succeeds_after_failure(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise RuntimeError("Errore temporaneo")
            return "ok"

        result = gi._call_with_retry(flaky, retries=3, delays=(0, 0, 0))
        self.assertEqual(result, "ok")
        self.assertEqual(calls["n"], 2)

    @patch("generate_ideas.requests.post")
    def test_send_to_telegram_html_escape(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_post.return_value = mock_resp

        idea = {
            "id": "123_1",
            "channel": "ItPhonk",
            "priority": "ALTA",
            "title": "Test_Title <Special> & *Bold*",
            "genre": "Brazilian Phonk",
            "market": "Italian",
            "summary": "Hook <3s> & drop",
            "prompt": "Heavy 808s & cowbell",
        }
        gi.send_to_telegram(idea)

        mock_post.assert_called_once()
        kwargs = mock_post.call_args.kwargs
        self.assertEqual(kwargs["timeout"], 15)
        payload = kwargs["json"]
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertIn("&lt;Special&gt; &amp; *Bold*", payload["text"])
        buttons = payload["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(buttons[0]["callback_data"], "approve:123_1")
        self.assertEqual(buttons[1]["callback_data"], "reject:123_1")


if __name__ == "__main__":
    unittest.main()
