import unittest
from datetime import datetime, timedelta, timezone

from tests.support._test_env import install_test_env

install_test_env()

import yt_catalog_audit as yca


class TestYtCatalogAuditP04(unittest.TestCase):
    def test_dedupe_proposals_keeps_latest_active(self):
        now = datetime.now(timezone.utc)
        proposals = [
            {"id": "a1", "channel": "channel_b", "video_id": "v1", "kind": "video", "status": "pending", "created_at": (now - timedelta(days=2)).isoformat()},
            {"id": "a2", "channel": "channel_b", "video_id": "v1", "kind": "video", "status": "pending", "created_at": (now - timedelta(days=1)).isoformat()},
            {"id": "b1", "channel": "channel_b", "video_id": "v1", "kind": "video", "status": "applied", "created_at": (now - timedelta(days=1)).isoformat()},
            {"id": "c1", "channel": "channel_a", "video_id": "v2", "kind": "video", "status": "pending", "created_at": now.isoformat()},
        ]
        stats = yca.dedupe_proposals(proposals)
        self.assertEqual(stats["duplicates_removed"], 1)
        ids = [p["id"] for p in proposals]
        self.assertNotIn("a1", ids)
        self.assertIn("a2", ids)
        self.assertIn("b1", ids)  # non attivo-conflitto: applied non ? in ACTIVE_PROPOSAL_STATUSES? controlliamo
        self.assertIn("c1", ids)

    def test_dedupe_proposals_respects_limit_counter_logic(self):
        # budget reached quando saved >= max
        self.assertTrue(yca._audit_budget_reached(elapsed_s=1.0, saved=5, budget_s=999, max_props=5))
        self.assertFalse(yca._audit_budget_reached(elapsed_s=1.0, saved=4, budget_s=999, max_props=5))


if __name__ == "__main__":
    unittest.main()
