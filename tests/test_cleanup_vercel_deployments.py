import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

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


if __name__ == "__main__":
    unittest.main()
