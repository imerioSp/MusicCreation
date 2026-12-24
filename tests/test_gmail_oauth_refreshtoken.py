import time
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({
    "YT_OAUTH_STATE_SECRET": "test-state-secret",
    "YT_CLIENT_ID": "cid",
    "YT_CLIENT_SECRET": "csec",
    "YT_OAUTH_REDIRECT_URI": "https://app.example.com/yt-auth/callback",
    "YT_OAUTH_BASE_URL": "https://app.example.com",
})
ensure_vercel_bot_on_path()

from api import webhook as wh
from api import webhook_youtube_auth as yta


class TestGmailOAuthRefreshToken(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()
        env_patch = patch.dict(
            "os.environ",
            {
                "YT_OAUTH_STATE_SECRET": "test-state-secret",
                "YT_CLIENT_ID": "cid",
                "YT_CLIENT_SECRET": "csec",
                "GMAIL_CLIENT_ID": "",
                "GMAIL_CLIENT_SECRET": "",
                "YT_OAUTH_REDIRECT_URI": "https://app.example.com/yt-auth/callback",
                "YT_OAUTH_BASE_URL": "https://app.example.com",
            },
            clear=False,
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)

    @patch("api.webhook.tg_post")
    def test_refreshtoken_gmail_shortcut_sends_all_four_links(self, mock_tg):
        update = {
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "/refreshtoken gmail",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        msgs = [c.args[1]["text"] for c in mock_tg.call_args_list if c.args and c.args[0] == "sendMessage"]
        joined = "\n".join(msgs)
        for secret in (
            "GMAIL_REFRESH_ACCOUNT1",
            "GMAIL_REFRESH_ACCOUNT2",
            "GMAIL_REFRESH_ACCOUNT3",
            "GMAIL_REFRESH_ACCOUNT4",
        ):
            self.assertIn(secret, joined)
        for key in ("gmail_account1", "gmail_account2", "gmail_account3", "gmail_account4"):
            self.assertIn(f"/yt-auth/start?channel={key}", joined)

    def test_start_for_gmail_uses_gmail_scopes_and_login_hint(self):
        fake_flow = MagicMock()
        fake_flow.code_verifier = "cv_gmail_1"
        fake_flow.authorization_url.return_value = ("https://accounts.google.com/o/oauth2/auth?gmail=1", "st")
        token = yta.sign_state("account1", "42", secret="test-state-secret", now=int(time.time()), ttl=600)

        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow) as mock_build:
            resp = self.client.get(f"/yt-auth/start?channel=account1&state={token}")

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(mock_build.call_args.kwargs["scopes"], yta.GMAIL_SCOPES)
        self.assertEqual(fake_flow.authorization_url.call_args.kwargs["login_hint"], "account1@example.com")

    def test_callback_gmail_syncs_only_github_secret_and_hides_token(self):
        token = yta.sign_state("account3", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_flow = MagicMock(credentials=MagicMock(refresh_token="GMAIL_RT_ACCOUNT3_SECRET"))
        fake_flow.fetch_token.return_value = None

        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
            with patch("api.webhook_youtube_auth.verify_gmail_identity", return_value={"email": "account3@example.com"}):
                with patch("api.webhook_youtube_auth.update_github_actions_secret", return_value=(True, "Aggiornato su GitHub Actions Secrets")) as m_gh:
                    with patch("api.webhook_youtube_auth.update_vercel_env_var") as m_vc:
                        resp = self.client.get(f"/yt-auth/callback?state={token}&code=auth_gmail_1")

        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertEqual(
            [c.args for c in m_gh.call_args_list],
            [
                ("GMAIL_REFRESH_ACCOUNT3", "GMAIL_RT_ACCOUNT3_SECRET"),
                ("YT_CLIENT_ID", "cid"),
                ("YT_CLIENT_SECRET", "csec"),
            ],
        )
        m_vc.assert_not_called()
        self.assertIn("Sincronizzazione automatica completata", body)
        self.assertNotIn("GMAIL_RT_ACCOUNT3_SECRET", body)

    def test_callback_gmail_rejects_different_google_account_by_default(self):
        token = yta.sign_state("account4", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_flow = MagicMock(credentials=MagicMock(refresh_token="DIFFERENT_ACC_TOKEN"))
        fake_flow.fetch_token.return_value = None

        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
            with patch("api.webhook_youtube_auth.verify_gmail_identity", return_value={"email": "other@example.com"}):
                with patch("api.webhook_youtube_auth.update_github_actions_secret") as m_gh:
                    resp = self.client.get(f"/yt-auth/callback?state={token}&code=auth_different")

        self.assertEqual(resp.status_code, 400)
        m_gh.assert_not_called()
        self.assertNotIn("DIFFERENT_ACC_TOKEN", resp.get_data(as_text=True))

    def test_callback_state_is_single_use(self):
        token = yta.sign_state("account3", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_flow = MagicMock(credentials=MagicMock(refresh_token="GMAIL_RT"))
        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
            with patch("api.webhook_youtube_auth.verify_gmail_identity", return_value={"email": "account3@example.com"}):
                with patch("api.webhook_youtube_auth.update_github_actions_secret", return_value=(True, "ok")):
                    first = self.client.get(f"/yt-auth/callback?state={token}&code=a")
                    second = self.client.get(f"/yt-auth/callback?state={token}&code=a")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)

    @patch("api.webhook.tg_post")
    def test_refreshtoken_unknown_gmail_target_does_not_crash(self, mock_tg):
        update = {"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken gmail_demo"}}
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Uso:", str(mock_tg.call_args_list[-1]))

    @patch("api.webhook.tg_post")
    def test_refreshtoken_sync_pushes_oauth_client_to_github_without_leaking_secrets(self, mock_tg):
        update = {
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "/refreshtoken sync",
            }
        }
        with patch("api.webhook_youtube_auth.update_github_actions_secret", return_value=(True, "Aggiornato su GitHub Actions Secrets")) as m_gh:
            resp = self.client.post("/api/webhook", json=update)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [c.args for c in m_gh.call_args_list],
            [("YT_CLIENT_ID", "cid"), ("YT_CLIENT_SECRET", "csec")],
        )
        msgs = [c.args[1]["text"] for c in mock_tg.call_args_list if c.args and c.args[0] == "sendMessage"]
        joined = "\n".join(msgs)
        self.assertIn("YT_CLIENT_ID", joined)
        self.assertIn("YT_CLIENT_SECRET", joined)
        self.assertNotIn("csec", joined)


if __name__ == "__main__":
    unittest.main()
