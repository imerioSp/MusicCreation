import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({
    "YT_OAUTH_STATE_SECRET": "test-state-secret",
    "YT_CLIENT_ID": "cid",
    "YT_CLIENT_SECRET": "csec",
    "YT_OAUTH_REDIRECT_URI": "https://app.example.com/yt-auth/callback",
})
ensure_vercel_bot_on_path()

from api import webhook as wh
from api import webhook_youtube_auth as yta


class TestYoutubeOAuthAutoSync(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_cli_scripts_are_removed_and_pynacl_declared(self):
        root = Path(__file__).resolve().parents[1]
        self.assertFalse((root / "youtube_auth.py").exists())
        self.assertFalse((root / "vercel_bot" / "api" / "youtube_auth.py").exists())
        pyproject = (root / "vercel_bot" / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("pynacl", pyproject.lower())

    def test_update_github_actions_secret_encrypts_and_puts(self):
        pk_resp = MagicMock(status_code=200)
        pk_resp.json.return_value = {"key_id": "key_123", "key": "ZmFrZV9wdWJsaWNfa2V5"}
        put_resp = MagicMock(status_code=204)

        with patch.dict("os.environ", {"GITHUB_SECRETS_TOKEN": "ghp_real_secret_token"}, clear=False):
            with patch("api.webhook_youtube_auth.requests.get", return_value=pk_resp) as m_get:
                with patch("api.webhook_youtube_auth._encrypt_github_secret", return_value="ENC_VAL") as m_enc:
                    with patch("api.webhook_youtube_auth.requests.put", return_value=put_resp) as m_put:
                        ok, msg = yta.update_github_actions_secret("YT_REFRESH_TOKEN_CHANNEL_B", "NEW_RT_VAL")

        self.assertTrue(ok)
        self.assertIn("GitHub", msg)
        m_get.assert_called_once()
        m_enc.assert_called_once_with("ZmFrZV9wdWJsaWNfa2V5", "NEW_RT_VAL")
        self.assertEqual(m_put.call_args.kwargs["json"], {"encrypted_value": "ENC_VAL", "key_id": "key_123"})

    def test_update_vercel_env_var_upserts_and_triggers_deploy_hook(self):
        post_env = MagicMock(status_code=200)
        post_hook = MagicMock(status_code=201)

        with patch.dict("os.environ", {
            "VERCEL_TOKEN": "vc_tok_123",
            "VERCEL_PROJECT_ID": "prj_abc123",
            "VERCEL_TEAM_ID": "team_xyz",
            "VERCEL_DEPLOY_HOOK_URL": "https://api.vercel.com/v1/integrations/deploy/hook123",
        }, clear=False):
            with patch("api.webhook_youtube_auth.requests.post", side_effect=[post_env, post_hook]) as m_post:
                ok, msg = yta.update_vercel_env_var("YT_REFRESH_TOKEN_CHANNEL_A", "NEW_RT_CHANNEL_A")

        self.assertTrue(ok)
        self.assertIn("redeploy avviato", msg)
        self.assertEqual(m_post.call_count, 2)
        first_url = m_post.call_args_list[0].args[0]
        self.assertIn("prj_abc123", first_url)
        self.assertIn("upsert=true", first_url)
        self.assertIn("teamId=team_xyz", first_url)
        self.assertEqual(m_post.call_args_list[0].kwargs["json"]["key"], "YT_REFRESH_TOKEN_CHANNEL_A")
        self.assertEqual(m_post.call_args_list[0].kwargs["json"]["type"], "encrypted")

    def test_callback_hides_raw_token_when_both_github_and_vercel_sync_succeed(self):
        token_state = yta.sign_state("channel_b", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
        fake_creds = MagicMock(refresh_token="TOP_SECRET_RT_999")
        fake_flow = MagicMock(credentials=fake_creds)
        fake_flow.fetch_token.return_value = None

        sync_ok = {
            "github": {"ok": True, "detail": "Aggiornato su GitHub Actions Secrets"},
            "vercel": {"ok": True, "detail": "Aggiornato su Vercel + redeploy avviato"},
        }
        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
            with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC1", "title": "Channel B"}), \
                    patch("api.webhook_youtube_auth.expected_channel_identity", return_value={"id": "UC1"}):
                with patch("api.webhook_youtube_auth.sync_refresh_token_targets", return_value=sync_ok) as m_sync:
                    resp = self.client.get(f"/yt-auth/callback?state={token_state}&code=auth123")

        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        m_sync.assert_called_once_with("YT_REFRESH_TOKEN_CHANNEL_B", "TOP_SECRET_RT_999")
        self.assertIn("Sincronizzazione automatica completata", body)
        self.assertNotIn("TOP_SECRET_RT_999", body)


if __name__ == "__main__":
    unittest.main()
