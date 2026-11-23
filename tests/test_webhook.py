import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ["TELEGRAM_TOKEN"] = "123456:TESTTOKEN"
os.environ["GITHUB_TOKEN"] = "ghp_test"
os.environ["ALLOWED_USER_ID"] = "42"

from api import webhook as wh


class TestWebhook(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_healthcheck_get(self):
        resp = self.client.get("/api/webhook")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attivo", resp.get_data(as_text=True))

    def test_resolve_artist_name(self):
        self.assertEqual(wh.resolve_artist_name({"channel": "ItPhonk"}), "ItPhonk")
        self.assertEqual(wh.resolve_artist_name({"artist": "itphonk"}), "ItPhonk")
        self.assertEqual(wh.resolve_artist_name({"channel": "spim ai project (Traduzioni)"}), "spim ai project")
        self.assertEqual(wh.resolve_artist_name({}), "spim ai project")

    @patch("api.webhook.tg_post")
    def test_unauthorized_user_blocked(self, mock_tg):
        update = {
            "callback_query": {
                "id": "cb1",
                "from": {"id": 999},
                "message": {"chat": {"id": 10}, "message_id": 20},
                "data": "approve:1_1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_tg.assert_called_once_with(
            "answerCallbackQuery",
            {"callback_query_id": "cb1", "text": "Non autorizzato."},
        )

    @patch("api.webhook.tg_post")
    def test_malformed_callback_data_handled(self, mock_tg):
        update = {
            "callback_query": {
                "id": "cb2",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 20},
                "data": "senza_due_punti",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_tg.assert_called_once()
        self.assertIn("non riconosciuta", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_music_workflow", return_value=(True, "ItPhonk"))
    @patch("api.webhook.update_history_and_get_idea")
    def test_approve_flow_html_escaped(self, mock_update, mock_trigger, mock_tg):
        mock_update.return_value = ({
            "id": "1_1",
            "title": "Ciao <Enrico> & Papi",
            "prompt": "phonk prompt",
            "genre": "Phonk",
            "market": "Italian",
            "channel": "ItPhonk",
        }, False)
        update = {
            "callback_query": {
                "id": "cb3",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 20},
                "data": "approve:1_1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_update.assert_called_once_with("1_1", "approved")
        mock_trigger.assert_called_once()

        send_calls = [c for c in mock_tg.call_args_list if c.args[0] == "sendMessage"]
        self.assertEqual(len(send_calls), 1)
        msg_payload = send_calls[0].args[1]
        self.assertEqual(msg_payload["parse_mode"], "HTML")
        self.assertIn("Ciao &lt;Enrico&gt; &amp; Papi", msg_payload["text"])



    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_music_workflow")
    @patch("api.webhook.trigger_grok_translation", return_value=(True, "HTTP 200"))
    @patch("api.webhook.update_history_and_get_idea")
    def test_approve_translation_routes_to_grok(self, mock_update, mock_grok, mock_gh, mock_tg):
        mock_update.return_value = ({
            "id": "2_3",
            "title": "You're Under Arrest in Italiano",
            "prompt": "K-pop Italian adaptation",
            "genre": "Pop / Dance",
            "market": "Italian",
            "channel": "spim ai project (Traduzioni)",
        }, False)
        update = {
            "callback_query": {
                "id": "cb4",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 21},
                "data": "approve:2_3",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_grok.assert_called_once()
        mock_gh.assert_not_called()


    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.update_pending_mail")
    def test_mail_send_dispatches_send_workflow(self, mock_update, mock_post, mock_tg):
        mock_update.return_value = ({
            "id": "m_1",
            "sender_account": "itphonk0@gmail.com",
            "to_email": "curator@example.com",
            "curator_name": "Test Curator",
        }, False)
        mock_post.return_value.status_code = 204
        update = {
            "callback_query": {
                "id": "cb_mail_1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 30},
                "data": "mail_send:m_1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_called_once()

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.update_pending_mail")
    def test_mail_trash_does_not_dispatch(self, mock_update, mock_post, mock_tg):
        mock_update.return_value = ({
            "id": "m_2",
            "sender_account": "spimaiproject@gmail.com",
            "to_email": "curator@example.com",
            "curator_name": "Trash Curator",
        }, False)
        update = {
            "callback_query": {
                "id": "cb_mail_2",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 31},
                "data": "mail_trash:m_2",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_not_called()


    @patch("api.webhook.handle_spese_command")
    def test_spese_command_invoked_for_authorized_user(self, mock_spese):
        update = {
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "/spese",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_spese.assert_called_once_with(10)

if __name__ == "__main__":
    unittest.main()
