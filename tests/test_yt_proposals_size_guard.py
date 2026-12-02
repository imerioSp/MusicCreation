import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ["TESTING"] = "1"

import yt_catalog_audit as yca


class TestYtProposalsSizeGuard(unittest.TestCase):
    def test_prune_and_compact_reduces_size_and_preserves_pending_and_recent_cooldown(self):
        now = datetime.now(timezone.utc)
        big_text = "X" * 8000
        proposals = []

        # 30 proposte chiuse vecchie (>30gg)
        for i in range(30):
            proposals.append({
                "id": f"old_{i}",
                "video_id": f"v_old_{i}",
                "status": "applied_all",
                "created_at": (now - timedelta(days=45)).isoformat(),
                "applied_at": (now - timedelta(days=40)).isoformat(),
                "current": {"title": f"Old {i}", "description": big_text, "tags": ["a", "b"]},
                "proposed": {"new_title": f"New Old {i}", "new_description": big_text, "new_tags": ["c"]},
            })

        # 1 proposta chiusa recente (3gg fa: deve restare per il cooldown 7gg)
        proposals.append({
            "id": "recent_applied",
            "video_id": "v_recent",
            "status": "applied_meta",
            "created_at": (now - timedelta(days=4)).isoformat(),
            "applied_at": (now - timedelta(days=3)).isoformat(),
            "current": {"title": "Recent", "description": big_text},
            "proposed": {"new_title": "New Recent", "new_description": big_text},
        })

        # 1 proposta pending (non deve MAI perdere description/new_description)
        proposals.append({
            "id": "pending_1",
            "video_id": "v_pending",
            "status": "pending",
            "created_at": now.isoformat(),
            "current": {"title": "Pending", "description": "Keep current desc"},
            "proposed": {"new_title": "New Pending", "new_description": "Keep new desc"},
        })

        stats = yca.prune_and_compact_proposals_for_size(proposals, max_bytes=15_000)
        self.assertLessEqual(stats["bytes_after"], 20_000)
        by_id = {p["id"]: p for p in proposals}
        self.assertIn("pending_1", by_id)
        self.assertEqual(by_id["pending_1"]["proposed"]["new_description"], "Keep new desc")
        self.assertIn("recent_applied", by_id)
        self.assertEqual(by_id["recent_applied"]["video_id"], "v_recent")


if __name__ == "__main__":
    unittest.main()
