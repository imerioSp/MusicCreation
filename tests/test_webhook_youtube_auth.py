import time
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"YT_OAUTH_STATE_SECRET": "test-state-secret", "YT_OAUTH_REDIRECT_URI": "https://music-creation-psi.vercel.app/yt-auth/callback", "YT_OAUTH_BASE_URL": "https://music-creation-psi.vercel.app"})

ensure_vercel_bot_on_path()

from api import webhook as wh
from api import webhook_youtube_auth as yta


class TestYoutubeAuthState(unittest.TestCase):
    def test_sign_and_verify_state_roundtrip(self):
        token = yta.sign_state("itphonk", "42", secret="sec", now=1000, ttl=600)
        payload = yta.verify_state(token, secret="sec", now=1200)
        self.assertEqual(payload["c"], "itphonk")
        self.assertEqual(payload["u"], "42")
        self.assertEqual(payload["iat"], 1000)
        self.assertEqual(payload["exp"], 1600)

    def test_verify_state_rejects_wrong_secret(self):
        token = yta.sign_state("spim", "42", secret="sec", now=1000, ttl=600)
        with self.assertRaises(ValueError):
            yta.verify_state(token, secret="other", now=1200)

    def test_verify_state_rejects_expired(self):
        token = yta.sign_state("itphonk", "42", secret="sec", now=1000, ttl=600)
        with self.assertRaises(ValueError):
            yta.verify_state(token, secret="sec", now=1601)

    def test_verify_state_rejects_tampered_channel(self):
        token = yta.sign_state("itphonk", "42", secret="sec", now=1000, ttl=600)
        payload_b64, sig_b64 = token.rsplit(".", 1)
        # tamper payload by replacing it with another valid-looking payload but keep old sig
        other = yta.sign_state("spim", "42", secret="sec", now=1000, ttl=600)
        other_payload = other.split(".")[0]
        tampered = other_payload + "." + sig_b64
        with self.assertRaises(ValueError):
            yta.verify_state(tampered, secret="sec", now=1200)

    def test_sign_state_rejects_bad_channel(self):
        with self.assertRaises(ValueError):
            yta.sign_state("bad", "42", secret="sec", now=1000)

    def test_sign_and_verify_state_roundtrip_with_code_verifier(self):
        token = yta.sign_state("itphonk", "42", secret="sec", now=1000, ttl=600, code_verifier="cv_test_123")
        payload = yta.verify_state(token, secret="sec", now=1200)
        self.assertEqual(payload["c"], "itphonk")
        self.assertEqual(payload["u"], "42")
        self.assertEqual(payload["cv"], "cv_test_123")

    def test_sign_state_omits_empty_code_verifier(self):
        token = yta.sign_state("itphonk", "42", secret="sec", now=1000, ttl=600, code_verifier="")
        payload = yta.verify_state(token, secret="sec", now=1200)
        self.assertNotIn("cv", payload)



class TestRefreshtokenCommand(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    @patch("api.webhook.tg_post")
    def test_non_admin_blocked(self, mock_tg):
        update = {
            "message": {
                "from": {"id": 999},
                "chat": {"id": 10},
                "text": "/refreshtoken itphonk",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        # no link sent; command handler not called for non-admin (webhook filters by _is_authorized)
        for call in mock_tg.call_args_list:
            payload = call.args[1] if len(call.args) > 1 else {}
            text = str(payload.get("text") or "")
            self.assertNotIn("/yt-auth/start", text)

    @patch("api.webhook.tg_post")
    def test_invalid_channel_rejected(self, mock_tg):
        update = {
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "/refreshtoken bad",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_tg.assert_called()
        payload = mock_tg.call_args.args[1]
        self.assertIn("Uso:", payload["text"])
        self.assertNotIn("/yt-auth/start", payload["text"])

    @patch("api.webhook.tg_post")
    def test_admin_gets_start_link(self, mock_tg):
        update = {
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "/refreshtoken itphonk",
            }
        }
        with patch.dict("os.environ", {"YT_OAUTH_STATE_SECRET": "test-state-secret", "YT_CLIENT_ID": "cid", "YT_CLIENT_SECRET": "csec", "YT_OAUTH_BASE_URL": "https://music-creation-psi.vercel.app"}, clear=False):
            resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(mock_tg.called)
        # find the sendMessage with the link
        msgs = [c.args[1] for c in mock_tg.call_args_list if c.args and c.args[0] == "sendMessage"]
        joined = "\n".join(str(m.get("text") or "") for m in msgs)
        self.assertIn("/yt-auth/start?channel=itphonk", joined)
        self.assertIn("state=", joined)
        self.assertIn("YT_REFRESH_TOKEN_ITPHONK", joined)
        # token must never appear (we don't have one here), and no secret leakage
        self.assertNotIn("test-state-secret", joined)
        self.assertNotIn("csec", joined)

    @patch("api.webhook.tg_post")
    def test_missing_secret_reports_config_error(self, mock_tg):
        update = {"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken spim"}}
        with patch.dict("os.environ", {"YT_OAUTH_STATE_SECRET": "", "YT_CLIENT_ID": "cid", "YT_CLIENT_SECRET": "csec"}, clear=False):
            resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        msgs = [c.args[1] for c in mock_tg.call_args_list if c.args and c.args[0] == "sendMessage"]
        self.assertTrue(any("YT_OAUTH_STATE_SECRET" in str(m.get("text")) for m in msgs))


class TestYtAuthStart(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def _env(self):
        return {"YT_OAUTH_STATE_SECRET": "test-state-secret", "YT_CLIENT_ID": "cid", "YT_CLIENT_SECRET": "csec", "YT_OAUTH_REDIRECT_URI": "https://music-creation-psi.vercel.app/yt-auth/callback"}

    def test_rejects_missing_state(self):
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get("/yt-auth/start?channel=itphonk&state=")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("non valido", resp.get_data(as_text=True).lower())

    def test_rejects_invalid_state(self):
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get("/yt-auth/start?channel=itphonk&state=bad.state")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_expired_state(self):
        with patch.dict("os.environ", self._env(), clear=False):
            token = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()) - 3600, ttl=600)
            resp = self.client.get(f"/yt-auth/start?channel=itphonk&state={token}")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("scad", resp.get_data(as_text=True).lower())

    def test_rejects_channel_mismatch(self):
        with patch.dict("os.environ", self._env(), clear=False):
            token = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
            resp = self.client.get(f"/yt-auth/start?channel=spim&state={token}")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_non_admin_uid_in_state(self):
        with patch.dict("os.environ", self._env(), clear=False):
            token = yta.sign_state("itphonk", "999", secret="test-state-secret", now=int(time.time()), ttl=600)
            resp = self.client.get(f"/yt-auth/start?channel=itphonk&state={token}")
        self.assertEqual(resp.status_code, 403)

    def test_redirects_to_google_for_valid_admin_state(self):
        fake_flow = MagicMock()
        fake_flow.authorization_url.return_value = ("https://accounts.google.com/o/oauth2/auth?x=1", "state")
        with patch.dict("os.environ", self._env(), clear=False):
            token = yta.sign_state("spim", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow) as mock_build:
                resp = self.client.get(f"/yt-auth/start?channel=spim&state={token}")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("accounts.google.com", resp.headers["Location"])
        mock_build.assert_called_once()
        _, kwargs = mock_build.call_args
        self.assertEqual(kwargs.get("state"), token)
        # ensure scope min youtube.upload
        called_scopes = kwargs.get("scopes")
        self.assertEqual(
            called_scopes,
            [
                "https://www.googleapis.com/auth/youtube",
                "https://www.googleapis.com/auth/youtube.force-ssl",
                "https://www.googleapis.com/auth/yt-analytics.readonly",
            ],
        )


class TestYtAuthCallback(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def _env(self):
        return {"YT_OAUTH_STATE_SECRET": "test-state-secret", "YT_CLIENT_ID": "cid", "YT_CLIENT_SECRET": "csec", "YT_OAUTH_REDIRECT_URI": "https://music-creation-psi.vercel.app/yt-auth/callback"}

    def test_rejects_invalid_state(self):
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get("/yt-auth/callback?state=bad&code=abc")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_expired_state(self):
        token = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()) - 3600, ttl=600)
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get(f"/yt-auth/callback?state={token}&code=abc")
        self.assertEqual(resp.status_code, 400)

    def test_rejects_non_admin_uid(self):
        token = yta.sign_state("itphonk", "999", secret="test-state-secret", now=int(time.time()), ttl=600)
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get(f"/yt-auth/callback?state={token}&code=abc")
        self.assertEqual(resp.status_code, 403)

    def test_rejects_google_error(self):
        token = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get(f"/yt-auth/callback?state={token}&error=access_denied")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("access_denied", resp.get_data(as_text=True))

    def test_rejects_missing_code(self):
        token = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        with patch.dict("os.environ", self._env(), clear=False):
            resp = self.client.get(f"/yt-auth/callback?state={token}")
        self.assertEqual(resp.status_code, 400)

    @patch("api.webhook.tg_post")
    def test_success_shows_token_once_and_never_telegrams(self, mock_tg):
        token_state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)

        fake_creds = MagicMock()
        fake_creds.refresh_token = "NEW_REFRESH_TOKEN_VALUE"
        fake_flow = MagicMock()
        fake_flow.credentials = fake_creds
        fake_flow.fetch_token.return_value = None

        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC123", "title": "ItPhonk"}):
                    resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")

        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("NEW_REFRESH_TOKEN_VALUE", body)
        self.assertIn("YT_REFRESH_TOKEN_ITPHONK", body)
        self.assertIn("ItPhonk", body)
        # Never sent to Telegram
        mock_tg.assert_not_called()
        # Never leak secrets
        self.assertNotIn("test-state-secret", body)
        self.assertNotIn("csec", body)

        # fetch_token called once with full callback URL (contains code) - internal only
        fake_flow.fetch_token.assert_called_once()


    @patch("api.webhook.tg_post")
    def test_callback_restores_pkce_code_verifier_from_state(self, mock_tg):
        token_state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600, code_verifier="cv_secret_verifier")
        fake_creds = MagicMock()
        fake_creds.refresh_token = "NEW_REFRESH_TOKEN_VALUE"
        fake_flow = MagicMock()
        fake_flow.credentials = fake_creds
        fake_flow.fetch_token.return_value = None
        fake_flow.code_verifier = None
        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC123", "title": "ItPhonk"}):
                    resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(fake_flow.code_verifier, "cv_secret_verifier")
        body = resp.get_data(as_text=True)
        self.assertNotIn("cv_secret_verifier", body)
        mock_tg.assert_not_called()

    @patch("api.webhook.tg_post")
    def test_success_still_shows_token_when_channel_verification_fails(self, mock_tg):
        token_state = yta.sign_state("spim", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_creds = MagicMock()
        fake_creds.refresh_token = "RT_SPIM"
        fake_flow = MagicMock()
        fake_flow.credentials = fake_creds

        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                with patch("api.webhook_youtube_auth.verify_channel_identity", side_effect=RuntimeError("boom")):
                    resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")

        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("RT_SPIM", body)
        self.assertIn("YT_REFRESH_TOKEN_SPIM", body)
        self.assertIn("Verifica canale non disponibile", body)
        mock_tg.assert_not_called()

    @patch("api.webhook.tg_post")
    def test_refuses_to_overwrite_refresh_token_of_another_channel(self, mock_tg):
        token_state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_creds = MagicMock()
        fake_creds.refresh_token = "NEW_TOKEN_WRONG_ACCOUNT"
        fake_flow = MagicMock()
        fake_flow.credentials = fake_creds

        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC_WRONG", "title": "Altro canale"}):
                    with patch("api.webhook_youtube_auth.expected_channel_identity", return_value={"id": "UC_ITPHONK"}):
                        with patch("api.webhook_youtube_auth.sync_refresh_token_targets") as m_sync:
                            resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")

        self.assertEqual(resp.status_code, 409)
        body = resp.get_data(as_text=True)
        self.assertIn("NON è stato sovrascritto", body)
        self.assertNotIn("NEW_TOKEN_WRONG_ACCOUNT", body)
        m_sync.assert_not_called()
        mock_tg.assert_not_called()

    @patch("api.webhook.tg_post")
    def test_syncs_when_authorized_channel_matches_expected(self, mock_tg):
        token_state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_creds = MagicMock()
        fake_creds.refresh_token = "NEW_TOKEN_OK"
        fake_flow = MagicMock()
        fake_flow.credentials = fake_creds
        sync_ok = {"github": {"ok": True, "detail": "ok"}, "vercel": {"ok": True, "detail": "ok"}}

        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC_ITPHONK", "title": "ItPhonk"}):
                    with patch("api.webhook_youtube_auth.expected_channel_identity", return_value={"id": "UC_ITPHONK"}):
                        with patch("api.webhook_youtube_auth.sync_refresh_token_targets", return_value=sync_ok) as m_sync:
                            resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")

        self.assertEqual(resp.status_code, 200)
        m_sync.assert_called_once()
        mock_tg.assert_not_called()

    @patch("api.webhook.tg_post")
    def test_exchange_failure_does_not_leak(self, mock_tg):
        token_state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_flow = MagicMock()
        fake_flow.fetch_token.side_effect = Exception("secret-ish-error")

        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
                resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=authcode123")

        self.assertEqual(resp.status_code, 400)
        body = resp.get_data(as_text=True)
        self.assertNotIn("secret-ish-error", body)
        self.assertNotIn("authcode123", body)
        mock_tg.assert_not_called()


if __name__ == "__main__":
    unittest.main()

    def test_valid_state_redirects_to_google_consent(self):
        # Regression: missing OAuth deps caused build_google_oauth_flow to fail and
        # yt_auth_start returned a generic 500. With deps present/mocked, it must redirect.
        state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_flow = MagicMock()
        fake_flow.authorization_url.return_value = ("https://accounts.google.com/o/oauth2/auth?x=1", "state-ignored")
        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow) as mock_build:
                resp = self.client.get(f"/yt-auth/start?channel=itphonk&state={state}")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("accounts.google.com", resp.headers.get("Location", ""))
        mock_build.assert_called_once()
        # ensure no secret leaked in redirect target
        self.assertNotIn("csec", resp.headers.get("Location", ""))

    def test_flow_build_failure_returns_generic_500_without_leaking_secret(self):
        state = yta.sign_state("itphonk", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        with patch.dict("os.environ", self._env(), clear=False):
            with patch("api.webhook_youtube_auth.build_google_oauth_flow", side_effect=ImportError("No module named google_auth_oauthlib")):
                resp = self.client.get(f"/yt-auth/start?channel=itphonk&state={state}")
        self.assertEqual(resp.status_code, 500)
        body = resp.get_data(as_text=True)
        self.assertIn("Impossibile avviare il flusso OAuth", body)
        self.assertNotIn("csec", body)
        self.assertNotIn("test-state-secret", body)


class TestVercelBotOauthDeps(unittest.TestCase):
    def test_pyproject_declares_google_oauth_deps(self):
        # Regression: Vercel bot deploy reads vercel_bot/pyproject.toml; OAuth flow needs Google libs.
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        pyproject = (root / "vercel_bot" / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("google-auth-oauthlib", pyproject)
        self.assertIn("google-api-python-client", pyproject)
        self.assertIn("google-auth", pyproject)
