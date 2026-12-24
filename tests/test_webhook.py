import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import webhook as wh


class TestWebhook(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_healthcheck_get(self):
        resp = self.client.get("/api/webhook")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attivo", resp.get_data(as_text=True))

    def test_resolve_artist_name(self):
        self.assertEqual(wh.resolve_artist_name({"channel": "Channel B"}), "Channel B")
        self.assertEqual(wh.resolve_artist_name({"artist": "channel_b"}), "Channel B")
        self.assertEqual(wh.resolve_artist_name({"channel": "Channel A (Traduzioni)"}), "Channel A")
        self.assertEqual(wh.resolve_artist_name({}), "Channel A")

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
    @patch("api.webhook.trigger_music_workflow", return_value=(True, "Channel B"))
    @patch("api.webhook.update_history_and_get_idea")
    def test_approve_flow_html_escaped(self, mock_update, mock_trigger, mock_tg):
        mock_update.return_value = ({
            "id": "1_1",
            "title": "Ciao <Enrico> & Papi",
            "prompt": "phonk prompt",
            "genre": "Phonk",
            "market": "Italian",
            "channel": "Channel B",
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
            "channel": "Channel A (Traduzioni)",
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
            "sender_account": "account4@example.com",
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
            "sender_account": "account3@example.com",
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


    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_single_approve_dispatches_apply_workflow(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [{"id": "b1_v1", "batch_id": "b1", "status": "pending"}]
        mock_get.return_value.json.return_value = {
            "sha": "sha123",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        update = {
            "callback_query": {
                "id": "cb_yt_1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 50},
                "data": "ytaudit_all:b1_v1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_called_once()
        mock_post.assert_called_once()
        dispatch_payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(dispatch_payload["inputs"], {"target_id": "b1_v1", "apply_mode": "all"})

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_single_delete_proposal_not_approved_by_generic_callback(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [{"id": "b7_v1", "batch_id": "b7", "status": "pending", "action": "delete"}]
        mock_get.return_value.json.return_value = {
            "sha": "sha777",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None

        update = {
            "callback_query": {
                "id": "cb_yt_8",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 57},
                "data": "ytaudit_all:b7_v1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_not_called()
        mock_post.assert_not_called()

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_reject_does_not_dispatch(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [{"id": "b1_v2", "batch_id": "b1", "status": "pending"}]
        mock_get.return_value.json.return_value = {
            "sha": "sha456",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None

        update = {
            "callback_query": {
                "id": "cb_yt_2",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 51},
                "data": "ytaudit_reject:b1_v2",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_called_once()
        mock_post.assert_not_called()

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_batch_all_updates_only_pending(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [
            {"id": "b2_v1", "batch_id": "b2", "status": "pending"},
            {"id": "b2_v2", "batch_id": "b2", "status": "rejected"},
        ]
        mock_get.return_value.json.return_value = {
            "sha": "sha789",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        update = {
            "callback_query": {
                "id": "cb_yt_3",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 52},
                "data": "ytaudit_batch_all:b2",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_called_once()
        self.assertEqual(
            mock_post.call_args.kwargs["json"]["inputs"],
            {"target_id": "b2", "apply_mode": "batch_all"},
        )
        saved = _json.loads(base64.b64decode(mock_put.call_args.kwargs["json"]["content"]).decode("utf-8"))
        self.assertEqual(saved[0]["status"], "approved_batch")
        self.assertEqual(saved[1]["status"], "rejected")


    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_batch_ignore_marks_only_pending_ignored_without_dispatch(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [
            {"id": "b3_v1", "batch_id": "b3", "status": "pending"},
            {"id": "b3_v2", "batch_id": "b3", "status": "applied_all"},
        ]
        mock_get.return_value.json.return_value = {
            "sha": "sha999",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None

        update = {
            "callback_query": {
                "id": "cb_yt_4",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 53},
                "data": "ytaudit_batch_ignore:b3",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_called_once()
        mock_post.assert_not_called()
        saved = _json.loads(base64.b64decode(mock_put.call_args.kwargs["json"]["content"]).decode("utf-8"))
        self.assertEqual(saved[0]["status"], "ignored")
        self.assertEqual(saved[1]["status"], "applied_all")


    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_batch_meta_dispatches_batch_meta(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [
            {"id": "b4_v1", "batch_id": "b4", "status": "pending"},
            {"id": "b4_v2", "batch_id": "b4", "status": "ignored"},
        ]
        mock_get.return_value.json.return_value = {
            "sha": "sha444",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        update = {
            "callback_query": {
                "id": "cb_yt_5",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 54},
                "data": "ytaudit_batch_meta:b4",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_post.assert_called_once()
        self.assertEqual(
            mock_post.call_args.kwargs["json"]["inputs"],
            {"target_id": "b4", "apply_mode": "batch_meta"},
        )
        saved = _json.loads(base64.b64decode(mock_put.call_args.kwargs["json"]["content"]).decode("utf-8"))
        self.assertEqual(saved[0]["status"], "approved_batch_meta")
        self.assertEqual(saved[1]["status"], "ignored")

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_batch_skips_delete_proposals(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [
            {"id": "b5_v1", "batch_id": "b5", "status": "pending", "action": "delete"},
            {"id": "b5_v2", "batch_id": "b5", "status": "pending", "action": "meta"},
        ]
        mock_get.return_value.json.return_value = {
            "sha": "sha555",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        update = {
            "callback_query": {
                "id": "cb_yt_6",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 55},
                "data": "ytaudit_batch_meta:b5",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        saved = _json.loads(base64.b64decode(mock_put.call_args.kwargs["json"]["content"]).decode("utf-8"))
        self.assertEqual(saved[0]["status"], "pending")
        self.assertEqual(saved[1]["status"], "approved_batch_meta")

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytaudit_batch_only_delete_does_not_dispatch(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [
            {"id": "b6_v1", "batch_id": "b6", "status": "pending", "action": "delete"},
        ]
        mock_get.return_value.json.return_value = {
            "sha": "sha666",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None

        update = {
            "callback_query": {
                "id": "cb_yt_7",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 56},
                "data": "ytaudit_batch_all:b6",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_not_called()
        mock_post.assert_not_called()


    @patch("api.webhook.handle_digest_command")
    def test_digest_command_invoked(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/digest"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_called_once_with(10)

    @patch("api.webhook.handle_curators_command")
    def test_curators_command_invoked(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/curators"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_called_once_with(10)

    @patch("api.webhook.handle_status_command")
    def test_status_command_invoked(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/status"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_called_once_with(10)

    @patch("api.webhook.handle_help_command")
    def test_help_command_blocked_for_unauthorized(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 999}, "chat": {"id": 10}, "text": "/help"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_not_called()


    @patch("api.webhook.handle_ideas_command")
    def test_ideas_command_invoked(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/ideas"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_called_once_with(10)

    @patch("api.webhook.handle_ytstats_command")
    def test_ytstats_command_invoked(self, mock_fn):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/ytstats"}})
        self.assertEqual(resp.status_code, 200)
        mock_fn.assert_called_once_with(10)


    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook.requests.put")
    @patch("api.webhook.requests.get")
    def test_ytpl_apply_dispatches_playlist_workflow(self, mock_get, mock_put, mock_post, mock_tg):
        import base64, json as _json
        proposals = [{"id": "pl_1_channel_a", "channel": "channel_a", "status": "pending"}]
        mock_get.return_value.json.return_value = {
            "sha": "sha_pl",
            "content": base64.b64encode(_json.dumps(proposals).encode("utf-8")).decode("utf-8"),
        }
        mock_get.return_value.raise_for_status.return_value = None
        mock_put.return_value.status_code = 200
        mock_put.return_value.raise_for_status.return_value = None
        mock_post.return_value.status_code = 204

        update = {
            "callback_query": {
                "id": "cb_pl_1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 60},
                "data": "ytpl_apply:pl_1_channel_a",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_put.assert_called_once()
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args.kwargs["json"]["inputs"], {"proposal_id": "pl_1_channel_a"})


    def test_root_route_healthcheck_get(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("attivo", resp.get_data(as_text=True))

    @patch("api.webhook.tg_post")
    @patch("api.webhook.requests.post")
    @patch("api.webhook._mutate_github_json_with_retry")
    def test_pend_ok_removes_only_clicked_button_row(self, mock_mut, mock_post, mock_tg):
        mock_mut.return_value = ({"id": "b1_v1", "status": "approved_all"}, False)
        mock_post.return_value.status_code = 204
        update = {
            "callback_query": {
                "id": "cb_p1",
                "from": {"id": 42},
                "message": {
                    "chat": {"id": 10},
                    "message_id": 77,
                    "reply_markup": {
                        "inline_keyboard": [
                            [
                                {"text": "✅ OK b1_v1", "callback_data": "pend_ok:yt:b1_v1"},
                                {"text": "❌ KO b1_v1", "callback_data": "pend_ko:yt:b1_v1"},
                            ],
                            [
                                {"text": "✅ OK b1_v2", "callback_data": "pend_ok:yt:b1_v2"},
                                {"text": "❌ KO b1_v2", "callback_data": "pend_ko:yt:b1_v2"},
                            ],
                        ]
                    },
                },
                "data": "pend_ok:yt:b1_v1",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        edit_calls = [c for c in mock_tg.call_args_list if c.args[0] == "editMessageReplyMarkup"]
        self.assertEqual(len(edit_calls), 1)
        remaining = edit_calls[0].args[1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0][0]["callback_data"], "pend_ok:yt:b1_v2")

    def test_normalize_sub_frequency_maps_legacy_casing(self):
        self.assertEqual(wh._normalize_sub_frequency("Yearly"), "yearly")
        self.assertEqual(wh._normalize_sub_frequency("MENSILE"), "monthly")
        self.assertEqual(wh._normalize_sub_frequency("trimestrale"), "quarterly")
        self.assertEqual(wh._normalize_sub_frequency("settimanale"), "weekly")
        self.assertEqual(wh._normalize_sub_frequency(""), "monthly")
        self.assertEqual(wh._normalize_sub_frequency(None), "monthly")
        self.assertEqual(wh._normalize_sub_frequency("mensile"), "monthly")
        self.assertEqual(wh._normalize_sub_frequency("annuo"), "yearly")
        self.assertEqual(wh._normalize_sub_frequency("sconosciuto"), "sconosciuto")

    def test_subscription_monthly_cost_by_frequency(self):
        self.assertAlmostEqual(wh._subscription_monthly_cost(120, "yearly"), 10.0)
        self.assertAlmostEqual(wh._subscription_monthly_cost(30, "quarterly"), 10.0)
        self.assertAlmostEqual(wh._subscription_monthly_cost(10, "weekly"), 43.3)
        self.assertAlmostEqual(wh._subscription_monthly_cost(9.99, "monthly"), 9.99)
        self.assertAlmostEqual(wh._subscription_monthly_cost(100, "Yearly"), 100.0 / 12.0)
        self.assertEqual(wh._subscription_monthly_cost(None, "monthly"), 0.0)
        self.assertEqual(wh._subscription_monthly_cost("", "monthly"), 0.0)

if __name__ == "__main__":
    unittest.main()
