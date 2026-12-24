import io
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({
    "YT_OAUTH_STATE_SECRET": "test-state-secret",
    "YT_CLIENT_ID": "cid",
    "YT_CLIENT_SECRET": "csec",
    "INTERNAL_API_SECRET": "internal-test-secret",
})
ensure_vercel_bot_on_path()

import scheduled_posts_audit as saud
import smart_scheduler
from api import internal_api
from api import webhook as wh
from api import webhook_youtube_auth as yta


class TestReviewHardening(unittest.TestCase):
    def test_youtube_auth_requests_full_operational_scopes(self):
        self.assertIn("https://www.googleapis.com/auth/youtube", yta.SCOPES)
        self.assertIn("https://www.googleapis.com/auth/youtube.force-ssl", yta.SCOPES)
        self.assertIn("https://www.googleapis.com/auth/yt-analytics.readonly", yta.SCOPES)

    def test_callback_error_log_does_not_leak_auth_code_and_mentions_github_and_vercel(self):
        client = wh.app.test_client()
        token_state = yta.sign_state("channel_b", "42", secret="test-state-secret", now=int(time.time()), ttl=600)

        fake_flow = MagicMock()
        fake_flow.fetch_token.side_effect = RuntimeError("invalid_grant code=SUPER_SECRET_OAUTH_CODE")
        buf = io.StringIO()
        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow):
            with redirect_stdout(buf):
                resp = client.get(f"/yt-auth/callback?state={token_state}&code=SUPER_SECRET_OAUTH_CODE")
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("SUPER_SECRET_OAUTH_CODE", buf.getvalue())

        fake_creds = MagicMock()
        fake_creds.refresh_token = "NEW_TOKEN_XYZ"
        fake_flow_ok = MagicMock()
        fake_flow_ok.credentials = fake_creds
        fake_flow_ok.fetch_token.return_value = None
        with patch("api.webhook_youtube_auth.build_google_oauth_flow", return_value=fake_flow_ok):
            with patch("api.webhook_youtube_auth.verify_channel_identity", return_value={"id": "UC1", "title": "Channel B"}),                     patch("api.webhook_youtube_auth.expected_channel_identity", return_value={"id": "UC1"}):
                token_state = yta.sign_state("channel_b", "42", secret="test-state-secret", now=int(time.time()), ttl=600)
                ok_resp = client.get(f"/yt-auth/callback?state={token_state}&code=abc")
        self.assertEqual(ok_resp.status_code, 200)
        body = ok_resp.get_data(as_text=True)
        self.assertIn("GitHub Actions Secrets", body)
        self.assertIn("Vercel", body)

    def test_scheduled_posts_audit_uses_youtube_6h_and_social_24h_by_default(self):
        self.assertEqual(saud._effective_gap_hours("youtube"), float(smart_scheduler.YT_MIN_GAP_HOURS))
        self.assertEqual(saud._effective_gap_hours("youtube_short"), float(smart_scheduler.YT_MIN_GAP_HOURS))
        self.assertEqual(saud._effective_gap_hours("instagram"), 24.0)
        self.assertEqual(saud._effective_gap_hours("youtube", 24.0), 24.0)

        now = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
        yt_items = [
            {
                "platform": "youtube",
                "channel": "channel_b",
                "artist": "Channel B",
                "target_id": "yt1",
                "title": "Video 1",
                "current_at": "2026-12-11T10:00:00Z",
            },
            {
                "platform": "youtube",
                "channel": "channel_b",
                "artist": "Channel B",
                "target_id": "yt2",
                "title": "Video 2 (+8h: valido per policy 6h)",
                "current_at": "2026-12-11T18:00:00Z",
            },
        ]
        props = saud.compute_reschedule_proposals(yt_items, now_utc=now, market="Italian")
        self.assertEqual(len(props), 2)
        self.assertFalse(props[0]["has_gap_conflict"])
        self.assertFalse(props[1]["has_gap_conflict"])

    def test_internal_dashboard_parallel_aggregates_all_sections(self):
        client = wh.app.test_client()
        fake_runs_resp = MagicMock(status_code=200)
        fake_runs_resp.json.return_value = {"workflow_runs": [{"id": 1, "name": "CI", "status": "completed"}]}
        with patch.object(wh, "_gh_get_json_content", return_value=[{"id": "1", "title": "Hit", "status": "pending"}]):
            with patch.object(wh, "_http_get", return_value=fake_runs_resp):
                resp = client.get("/api/internal/dashboard", headers={"X-Internal-Secret": "internal-test-secret"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["pending"]["mails"], 1)
        self.assertEqual(data["pending"]["yt_proposals"], 1)
        self.assertEqual(len(data["recent"]), 1)
        self.assertEqual(len(data["runs"]), 1)


if __name__ == "__main__":
    unittest.main()
