"""Copertura dei moduli introdotti dallo split di webhook.py (PR #106).

I test storici patchano i simboli su ``api.webhook`` e non importano mai i
moduli figli: una regressione come un ``import`` mancante in
``webhook_commands`` (``html``, ``ThreadPoolExecutor``, ``_is_mock_fn``,
``_normalize_sub_frequency``, ``_subscription_monthly_cost``) restava verde.
Qui esercitiamo i moduli figli direttamente, senza rete.
"""
import base64
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import webhook as wh
from api import webhook_auth, webhook_callbacks, webhook_commands, webhook_constants
from api import webhook_github_state, webhook_go_routes, webhook_transport


def _fake_get(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def _gh_content(items):
    raw = json.dumps(items).encode("utf-8")
    return {"content": base64.b64encode(raw).decode("ascii")}


class TestWebhookModuleWiring(unittest.TestCase):
    def test_handlers_are_reexported_with_same_identity(self):
        pairs = [
            (wh.handle_spese_command, webhook_commands.handle_spese_command),
            (wh.handle_digest_command, webhook_commands.handle_digest_command),
            (wh.handle_curators_command, webhook_commands.handle_curators_command),
            (wh.handle_status_command, webhook_commands.handle_status_command),
            (wh.handle_ideas_command, webhook_commands.handle_ideas_command),
            (wh.handle_ytstats_command, webhook_commands.handle_ytstats_command),
            (wh.handle_ytaudit_command, webhook_commands.handle_ytaudit_command),
            (wh.handle_pulse_command, webhook_commands.handle_pulse_command),
            (wh.handle_syncmenu_command, webhook_commands.handle_syncmenu_command),
            (wh.resolve_artist_name, webhook_github_state.resolve_artist_name),
            (wh.update_history_and_get_idea, webhook_github_state.update_history_and_get_idea),
            (wh.handle_callback, webhook_callbacks.handle_callback),
        ]
        for exported, original in pairs:
            self.assertIs(exported, original)

    def test_command_module_has_all_runtime_helpers(self):
        for name in (
            "html",
            "ThreadPoolExecutor",
            "_is_mock_fn",
            "_normalize_sub_frequency",
            "_subscription_monthly_cost",
        ):
            self.assertTrue(hasattr(webhook_commands, name), name)

    def test_constants_module_urls(self):
        self.assertTrue(webhook_constants.HISTORY_URL.endswith("/history.json"))
        self.assertEqual(webhook_constants.OWNER, "example-owner")
        self.assertEqual(webhook_constants.REPO, "MusicCreation")


class TestCommandHandlersRuntime(unittest.TestCase):
    def setUp(self):
        self.tg = patch.object(wh, "tg_post").start()
        self.addCleanup(patch.stopall)

    def test_status_command_escapes_workflow_runs(self):
        payload = {
            "workflow_runs": [
                {
                    "name": "Build <script>",
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": "2026-12-05T10:00:00Z",
                    "html_url": "https://github.com/example-owner/MusicCreation/actions/runs/1",
                }
            ]
        }
        with patch.object(wh, "_http_get", return_value=_fake_get(payload)):
            webhook_commands.handle_status_command(10)

        self.tg.assert_called_once()
        method, sent = self.tg.call_args.args
        self.assertEqual(method, "sendMessage")
        self.assertEqual(sent["parse_mode"], "HTML")
        self.assertIn("Build &lt;script&gt;", sent["text"])
        self.assertNotIn("Errore", sent["text"])

    def test_spese_command_escapes_service_and_computes_total(self):
        subs = [
            {"service": "<Evil>", "status": "active", "amount_eur": 10, "frequency": "monthly",
             "next_renewal_date": "2026-12-20", "account": "a1"},
            {"service": "Free", "status": "active", "amount_eur": 0, "frequency": "yearly",
             "next_renewal_date": "2026-12-21"},
            {"service": "Old", "status": "cancelled", "amount_eur": 99, "frequency": "monthly"},
        ]
        with patch.object(wh, "_http_get", return_value=_fake_get(_gh_content(subs))):
            webhook_commands.handle_spese_command(10)

        method, sent = self.tg.call_args.args
        self.assertEqual(method, "sendMessage")
        text = sent["text"]
        self.assertIn("&lt;Evil&gt;", text)
        self.assertNotIn("<Evil>", text)
        self.assertIn("Totale stimato", text)
        self.assertIn("10.00", text)
        self.assertIn("Da verificare", text)
        self.assertNotIn("Errore lettura", text)

    def test_curators_command_mocked_fetchers(self):
        curators = [{"curator_name": "<Cur>", "reply_outcome": "positive_added", "playlist_name": "P", "artist": "A"}]
        mails = [{"status": "pending"}, {"status": "sent"}]
        with patch.object(webhook_commands, "_is_mock_fn", return_value=True):
            with patch.object(
                wh,
                "_gh_get_json_content",
                side_effect=[curators, mails],
            ):
                webhook_commands.handle_curators_command(10)

        text = self.tg.call_args.args[1]["text"]
        self.assertIn("&lt;Cur&gt;", text)
        self.assertIn("inviati: 1", text)
        self.assertIn("in attesa: 1", text)
        self.assertNotIn("Errore /curators", text)

    def test_curators_command_threaded_path_with_plain_fetchers(self):
        curators = [{"curator_name": "Plain", "reply_outcome": "rejected"}]
        mails = [{"status": "pending"}]
        original = wh._gh_get_json_content
        wh._gh_get_json_content = lambda url: curators if "curators" in url else mails
        self.addCleanup(setattr, wh, "_gh_get_json_content", original)
        with patch.object(webhook_commands, "_is_mock_fn", return_value=False):
            webhook_commands.handle_curators_command(10)

        text = self.tg.call_args.args[1]["text"]
        self.assertIn("Plain", text)
        self.assertIn("Rifiuti / Pay-to-play", text)
        self.assertNotIn("Errore /curators", text)


class TestWebhookAuthModule(unittest.TestCase):
    def test_is_authorized_fail_closed_and_trims(self):
        self.assertFalse(webhook_auth.is_authorized("42", allowed_user_id=""))
        self.assertFalse(webhook_auth.is_authorized("42", allowed_user_id="   "))
        self.assertTrue(webhook_auth.is_authorized(42, allowed_user_id=" 42 "))
        self.assertFalse(webhook_auth.is_authorized("", allowed_user_id="42"))
        self.assertFalse(webhook_auth.is_authorized(None, allowed_user_id="42"))

    def test_gh_headers_prefers_env_token(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": "envtok"}, clear=False):
            headers = webhook_auth.gh_headers(github_token="argtok")
        self.assertEqual(headers["Authorization"], "Bearer envtok")
        self.assertEqual(headers["Accept"], "application/vnd.github+json")

    def test_gh_headers_falls_back_to_argument(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": ""}, clear=False):
            headers = webhook_auth.gh_headers(github_token="argtok")
        self.assertEqual(headers["Authorization"], "Bearer argtok")


class TestWebhookSecretEnforcement(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def _post(self, headers=None):
        return self.client.post("/api/webhook", json={}, headers=headers or {})

    def test_missing_secret_header_rejected(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", "s3cr3t"):
            self.assertEqual(self._post().status_code, 403)

    def test_prod_without_secret_rejected(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict(os.environ, {"VERCEL_ENV": "production", "ALLOW_INSECURE_WEBHOOK": ""}, clear=False):
                self.assertEqual(self._post().status_code, 403)

    def test_preview_without_secret_rejected(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict(os.environ, {"VERCEL_ENV": "preview", "ALLOW_INSECURE_WEBHOOK": ""}, clear=False):
                self.assertEqual(self._post().status_code, 403)

    def test_without_secret_rejected_when_not_explicitly_allowed(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict(os.environ, {"VERCEL_ENV": "development", "ALLOW_INSECURE_WEBHOOK": ""}, clear=False):
                self.assertEqual(self._post().status_code, 403)

    def test_without_secret_allowed_only_with_explicit_opt_in(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", ""):
            with patch.dict(os.environ, {"VERCEL_ENV": "development", "ALLOW_INSECURE_WEBHOOK": "1"}, clear=False):
                self.assertEqual(self._post().status_code, 200)

    def test_wrong_secret_rejected_and_correct_accepted(self):
        with patch.object(wh, "TELEGRAM_WEBHOOK_SECRET", "s3cr3t"):
            bad = self._post({"X-Telegram-Bot-Api-Secret-Token": "no"})
            good = self._post({"X-Telegram-Bot-Api-Secret-Token": "s3cr3t"})
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(good.status_code, 200)


class TestWebhookTransport(unittest.TestCase):
    def test_tg_post_builds_url_with_token(self):
        poster = MagicMock(return_value=MagicMock(status_code=200))
        webhook_transport.tg_post("sendMessage", {"chat_id": 1}, token="tok", http_post=poster)
        url = poster.call_args.args[0]
        self.assertEqual(url, "https://api.telegram.org/bottok/sendMessage")

    def test_tg_post_retries_without_parse_mode_on_400(self):
        first = MagicMock(status_code=400)
        second = MagicMock(status_code=200)
        poster = MagicMock(side_effect=[first, second])
        result = webhook_transport.tg_post(
            "sendMessage", {"chat_id": 1, "text": "x", "parse_mode": "HTML"}, token="tok", http_post=poster
        )
        self.assertIs(result, second)
        self.assertEqual(poster.call_count, 2)
        self.assertNotIn("parse_mode", poster.call_args.kwargs["json"])

    def test_tg_post_does_not_retry_400_without_parse_mode(self):
        first = MagicMock(status_code=400)
        poster = MagicMock(return_value=first)
        result = webhook_transport.tg_post("sendMessage", {"chat_id": 1}, token="tok", http_post=poster)
        self.assertIs(result, first)
        poster.assert_called_once()

    def test_is_mock_fn_detects_mock_and_plain(self):
        self.assertTrue(webhook_transport._is_mock_fn(MagicMock()))
        self.assertFalse(webhook_transport._is_mock_fn(len))


class TestGoRoutes(unittest.TestCase):
    TRACK = {
        "slug": "brano",
        "title": "Brano",
        "artist": "Artista",
        "spotify_url": "https://open.spotify.com/track/abc",
        "youtube_url": "https://www.youtube.com/watch?v=abc",
    }

    def setUp(self):
        self.client = wh.app.test_client()

    def test_catalog_returns_html(self):
        with patch.object(webhook_go_routes, "get_cached_public_catalog", return_value=[self.TRACK]):
            resp = self.client.get("/go")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers["Content-Type"])

    def test_unknown_slug_returns_404_catalog(self):
        with patch.object(webhook_go_routes, "get_cached_public_catalog", return_value=[self.TRACK]):
            resp = self.client.get("/go/zzz-nope")
        self.assertEqual(resp.status_code, 404)

    def test_spotify_redirect_is_302(self):
        with patch.object(webhook_go_routes, "get_cached_public_catalog", return_value=[self.TRACK]):
            resp = self.client.get("/go/brano?to=spotify")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("open.spotify.com", resp.headers["Location"])

    def test_unsafe_redirect_target_is_not_followed(self):
        track = dict(self.TRACK, spotify_url="javascript:alert(1)")
        with patch.object(webhook_go_routes, "get_cached_public_catalog", return_value=[track]):
            resp = self.client.get("/go/brano?to=spotify")
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("Location", resp.headers)

    def test_youtube_redirect_is_302(self):
        with patch.object(webhook_go_routes, "get_cached_public_catalog", return_value=[self.TRACK]):
            resp = self.client.get("/go/brano?to=youtube")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("youtube.com", resp.headers["Location"])


if __name__ == "__main__":
    unittest.main()
