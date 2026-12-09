import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from scripts import cleanup_vercel_deployments as cvd

DAY_MS = 86_400 * 1000


class TestCleanupVercelDeployments(unittest.TestCase):
    def test_select_protects_live_prod_latest_prods_recent_and_building(self):
        now_ms = 1_800_000_000_000
        deployments = [
            # Produzione live molto vecchia (30gg) -> PROTETTA via protected_ids
            {"uid": "dpl_live_prod", "target": "production", "readyState": "READY", "created": now_ms - 30 * DAY_MS},
            # Ultime 2 produzioni READY (8gg e 10gg) -> PROTETTE da keep_latest_prod=2
            {"uid": "dpl_prod_latest", "target": "production", "readyState": "READY", "created": now_ms - 8 * DAY_MS},
            {"uid": "dpl_prod_rollback", "target": "production", "readyState": "READY", "created": now_ms - 10 * DAY_MS},
            # 3° produzione READY più vecchia (20gg, non live) -> ELIMINABILE
            {"uid": "dpl_prod_old", "target": "production", "readyState": "READY", "created": now_ms - 20 * DAY_MS},
            # Preview vecchia (5gg) -> ELIMINABILE
            {"uid": "dpl_prev_old", "target": "preview", "readyState": "READY", "created": now_ms - 5 * DAY_MS},
            # Preview in errore vecchia (4gg) -> ELIMINABILE
            {"uid": "dpl_err_old", "target": "preview", "readyState": "ERROR", "created": now_ms - 4 * DAY_MS},
            # Preview recente (2gg) -> PROTETTA (sotto soglia 3gg)
            {"uid": "dpl_prev_recent", "target": "preview", "readyState": "READY", "created": now_ms - 2 * DAY_MS},
            # Build ancora attiva -> PROTETTA
            {"uid": "dpl_building", "target": "preview", "readyState": "BUILDING", "created": now_ms - 6 * DAY_MS},
        ]

        to_del, stats = cvd.select_deployments_to_delete(
            deployments,
            now_ms=now_ms,
            min_age_days=3,
            keep_latest_prod=2,
            protected_ids={"dpl_live_prod"},
        )
        ids = {d["uid"] for d in to_del}
        self.assertEqual(ids, {"dpl_prod_old", "dpl_prev_old", "dpl_err_old"})
        self.assertNotIn("dpl_live_prod", ids)
        self.assertNotIn("dpl_prod_latest", ids)
        self.assertNotIn("dpl_prod_rollback", ids)
        self.assertNotIn("dpl_prev_recent", ids)
        self.assertNotIn("dpl_building", ids)
        self.assertEqual(stats["active_build"], 1)
        self.assertEqual(stats["too_recent"], 1)

    def test_run_cleanup_dry_run_never_calls_delete(self):
        now_ms = 1_800_000_000_000
        fake_projects = [{"id": "prj_1", "name": "music-creation-psi", "protected_ids": {"dpl_live"}}]
        fake_deploys = [
            {"uid": "dpl_live", "target": "production", "readyState": "READY", "created": now_ms - 10 * DAY_MS},
            {"uid": "dpl_old", "target": "preview", "readyState": "READY", "created": now_ms - 7 * DAY_MS},
        ]
        with patch("scripts.cleanup_vercel_deployments.list_target_projects", return_value=fake_projects), \
             patch("scripts.cleanup_vercel_deployments.list_project_deployments", return_value=fake_deploys), \
             patch("scripts.cleanup_vercel_deployments.requests.delete") as mock_del:
            res = cvd.run_cleanup(token="vc_tok", dry_run=True, min_age_days=3, keep_latest_prod=1, now_ms=now_ms)

        mock_del.assert_not_called()
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["total_would_delete"], 1)
        self.assertEqual(res["total_deleted"], 0)

    def test_run_cleanup_deletes_old_deployments_via_v13_api(self):
        now_ms = 1_800_000_000_000
        fake_projects = [{"id": "prj_1", "name": "music-creation-psi", "protected_ids": {"dpl_live"}}]
        fake_deploys = [
            {"uid": "dpl_live", "target": "production", "readyState": "READY", "created": now_ms - 10 * DAY_MS},
            {"uid": "dpl_old_1", "target": "preview", "readyState": "READY", "created": now_ms - 4 * DAY_MS},
            {"uid": "dpl_old_2", "target": "preview", "readyState": "ERROR", "created": now_ms - 8 * DAY_MS},
        ]
        with patch("scripts.cleanup_vercel_deployments.list_target_projects", return_value=fake_projects), \
             patch("scripts.cleanup_vercel_deployments.list_project_deployments", return_value=fake_deploys), \
             patch("scripts.cleanup_vercel_deployments.requests.delete", return_value=MagicMock(status_code=200)) as mock_del:
            res = cvd.run_cleanup(token="vc_tok", dry_run=False, min_age_days=3, keep_latest_prod=1, now_ms=now_ms)

        self.assertEqual(res["total_deleted"], 2)
        self.assertEqual(res["total_errors"], 0)
        called_urls = [c.args[0] for c in mock_del.call_args_list]
        self.assertIn("https://api.vercel.com/v13/deployments/dpl_old_1", called_urls)
        self.assertIn("https://api.vercel.com/v13/deployments/dpl_old_2", called_urls)

    def test_workflow_exists_and_has_concurrency_and_schedule(self):
        wf = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "cleanup_vercel_deployments.yml"
        self.assertTrue(wf.is_file())
        txt = wf.read_text(encoding="utf-8")
        self.assertIn("concurrency:", txt)
        self.assertIn("schedule:", txt)
        self.assertIn("scripts/cleanup_vercel_deployments.py", txt)


class TestVercelTokenAutoSync(unittest.TestCase):
    def setUp(self):
        from api import webhook as wh

        self.client = wh.app.test_client()

    @patch("api.webhook.tg_post")
    def test_refreshtoken_vercel_syncs_token_and_team_without_leaking(self, mock_tg):
        env = {"VERCEL_TOKEN": "vc_secret_tok_999", "VERCEL_TEAM_ID": "team_abc"}
        update = {"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken vercel"}}
        with patch.dict("os.environ", env, clear=False):
            with patch("api.webhook_youtube_auth.update_github_actions_secret", return_value=(True, "Aggiornato su GitHub Actions Secrets")) as m_gh:
                resp = self.client.post("/api/webhook", json=update)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [c.args for c in m_gh.call_args_list],
            [("VERCEL_TOKEN", "vc_secret_tok_999"), ("VERCEL_TEAM_ID", "team_abc")],
        )
        msg = mock_tg.call_args.args[1]["text"]
        self.assertIn("VERCEL_TOKEN", msg)
        self.assertIn("VERCEL_TEAM_ID", msg)
        self.assertNotIn("vc_secret_tok_999", msg)
        self.assertNotIn("team_abc", msg)

    @patch("api.webhook.tg_post")
    def test_refreshtoken_vercel_reports_missing_token_without_calling_github(self, mock_tg):
        env = {"VERCEL_TOKEN": "", "VERCEL_TEAM_ID": ""}
        update = {"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken vercel"}}
        with patch.dict("os.environ", env, clear=False):
            with patch("api.webhook_youtube_auth.update_github_actions_secret") as m_gh:
                resp = self.client.post("/api/webhook", json=update)

        self.assertEqual(resp.status_code, 200)
        m_gh.assert_not_called()
        self.assertIn("non configurato", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    def test_refreshtoken_sync_also_syncs_vercel_token_when_configured(self, mock_tg):
        env = {
            "YT_CLIENT_ID": "cid",
            "YT_CLIENT_SECRET": "csec",
            "GMAIL_CLIENT_ID": "",
            "GMAIL_CLIENT_SECRET": "",
            "VERCEL_TOKEN": "vc_tok_sync",
            "VERCEL_TEAM_ID": "",
        }
        update = {"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/refreshtoken sync"}}
        with patch.dict("os.environ", env, clear=False):
            with patch("api.webhook_youtube_auth.update_github_actions_secret", return_value=(True, "Aggiornato su GitHub Actions Secrets")) as m_gh:
                resp = self.client.post("/api/webhook", json=update)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [c.args for c in m_gh.call_args_list],
            [("YT_CLIENT_ID", "cid"), ("YT_CLIENT_SECRET", "csec"), ("VERCEL_TOKEN", "vc_tok_sync")],
        )
        msg = mock_tg.call_args.args[1]["text"]
        self.assertIn("VERCEL_TOKEN", msg)
        self.assertNotIn("vc_tok_sync", msg)


if __name__ == "__main__":
    unittest.main()
