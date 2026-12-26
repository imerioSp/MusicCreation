import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import command_usage as cu
from api import webhook as wh
from scripts import check_oauth_tokens as cot


class TestCheckOAuthTokens(unittest.TestCase):
    def setUp(self):
        cu.clear_usage_cache()
        self.client = wh.app.test_client()

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", return_value=(True, 204))
    def test_checktokens_and_aliases_dispatch_workflow(self, mock_disp, mock_tg):
        for text in ("/checktokens", "/testtokens", "/verifytokens"):
            mock_disp.reset_mock()
            mock_tg.reset_mock()
            resp = self.client.post(
                "/api/webhook",
                json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": text}},
            )
            self.assertEqual(resp.status_code, 200)
            mock_disp.assert_called_once()
            self.assertEqual(mock_disp.call_args.args[2], "check_oauth_tokens.yml")
            self.assertIn("Verifica collegamenti YouTube", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.webhook._http_post")
    def test_refreshtoken_check_dispatches_workflow(self, mock_post, mock_tg):
        mock_post.return_value = MagicMock(status_code=204)
        resp = self.client.post(
            "/api/webhook",
            json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken check"}},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("check_oauth_tokens.yml/dispatches", mock_post.call_args.args[0])
        self.assertIn("Verifica collegamenti YouTube", mock_tg.call_args.args[1]["text"])

    def test_checktokens_registered_in_menu_catalog(self):
        names = [c["command"] for c in cu.build_telegram_commands_payload({})]
        self.assertIn("checktokens", names)
        self.assertEqual(cu.normalize_command("/testtokens"), "checktokens")
        self.assertEqual(cu.normalize_command("/verifytokens"), "checktokens")

    def test_run_all_checks_verifies_youtube_and_detects_issues(self):
        env = {
            "YT_CLIENT_ID": "cid",
            "YT_CLIENT_SECRET": "csec",
            "YT_REFRESH_TOKEN_CHANNEL_B": "rt_yt_ip",
            "YT_REFRESH_TOKEN_CHANNEL_A": "rt_yt_sp",
        }

        def fake_post(url, data=None, timeout=15):
            data = data or {}
            if url == cot.TOKEN_URL:
                rt = data.get("refresh_token")
                return MagicMock(status_code=200, json=lambda: {"access_token": f"at_{rt}"})
            if url == cot.TOKENINFO_URL:
                at = data.get("access_token", "")
                if at == "at_rt_yt_ip":
                    return MagicMock(
                        status_code=200,
                        json=lambda: {
                            "scope": "https://www.googleapis.com/auth/youtube https://www.googleapis.com/auth/youtube.force-ssl https://www.googleapis.com/auth/yt-analytics.readonly"
                        },
                    )
                return MagicMock(
                    status_code=200,
                    json=lambda: {"scope": "https://www.googleapis.com/auth/youtube"},
                )
            raise AssertionError(f"URL POST inatteso: {url}")

        def fake_get(url, params=None, headers=None, timeout=15):
            auth = (headers or {}).get("Authorization", "")
            if url == cot.YT_CHANNELS_URL:
                if "rt_yt_ip" in auth:
                    return MagicMock(status_code=200, json=lambda: {"items": [{"id": "UC_IP", "snippet": {"title": "Channel B"}}]})
                return MagicMock(status_code=200, json=lambda: {"items": [{"id": "UC_SP", "snippet": {"title": "Channel A"}}]})
            raise AssertionError(f"URL GET inatteso: {url}")

        with patch.dict(os.environ, env, clear=False):
            with patch("scripts.check_oauth_tokens.requests.post", side_effect=fake_post):
                with patch("scripts.check_oauth_tokens.requests.get", side_effect=fake_get):
                    report = cot.run_all_checks()

        self.assertNotIn("gmail", report)
        yt_by_alias = {x["alias"]: x for x in report["youtube"]}

        self.assertEqual(yt_by_alias["channel_b"]["status"], "ok")
        self.assertEqual(yt_by_alias["channel_a"]["status"], "warn")
        self.assertIn("analytics", yt_by_alias["channel_a"]["missing_scopes"])

        msg = cot.format_telegram_report(report)
        self.assertIn("Channel B (UC_IP)", msg)
        self.assertIn("scope mancanti", msg)
        self.assertNotIn("Gmail", msg)
        # Nessun token o secret nel testo inviato a Telegram
        for secret in ("rt_yt_ip", "at_rt_yt_ip", "csec"):
            self.assertNotIn(secret, msg)

    def test_workflow_file_exists_and_has_concurrency(self):
        wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "check_oauth_tokens.yml"
        self.assertTrue(wf.is_file())
        txt = wf.read_text(encoding="utf-8")
        self.assertIn("concurrency:", txt)
        self.assertIn("scripts/check_oauth_tokens.py", txt)


if __name__ == "__main__":
    unittest.main()
