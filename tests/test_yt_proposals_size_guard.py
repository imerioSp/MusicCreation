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
        self.assertGreater(stats["compacted"], 0)
        by_id = {p["id"]: p for p in proposals}
        self.assertIn("pending_1", by_id)
        self.assertEqual(by_id["pending_1"]["proposed"]["new_description"], "Keep new desc")
        self.assertIn("recent_applied", by_id)
        self.assertEqual(by_id["recent_applied"]["video_id"], "v_recent")

    def test_non_list_input_returns_zeros(self):
        self.assertEqual(
            yca.prune_and_compact_proposals_for_size("non-lista"),
            {"compacted": 0, "pruned": 0, "bytes_after": 0},
        )
        self.assertEqual(
            yca.prune_and_compact_proposals_for_size(None),
            {"compacted": 0, "pruned": 0, "bytes_after": 0},
        )

    def test_under_limit_no_compaction_no_pruning(self):
        now = datetime.now(timezone.utc)
        proposals = [
            {
                "id": "old_1",
                "video_id": "v1",
                "status": "applied_all",
                "created_at": (now - timedelta(days=45)).isoformat(),
                "applied_at": (now - timedelta(days=40)).isoformat(),
                "current": {"title": "Old", "description": "breve"},
                "proposed": {"new_title": "New", "new_description": "breve"},
            },
            {
                "id": "pending_1",
                "video_id": "v2",
                "status": "pending",
                "created_at": now.isoformat(),
                "current": {"title": "Pending", "description": "Keep desc"},
                "proposed": {"new_title": "New Pending", "new_description": "Keep new desc"},
            },
        ]
        stats = yca.prune_and_compact_proposals_for_size(proposals, max_bytes=1_000_000)
        self.assertEqual(stats["compacted"], 0)
        self.assertEqual(stats["pruned"], 0)
        self.assertLessEqual(stats["bytes_after"], 1_000_000)
        by_id = {p["id"]: p for p in proposals}
        self.assertEqual(by_id["old_1"]["current"]["description"], "breve")
        self.assertEqual(by_id["pending_1"]["proposed"]["new_description"], "Keep new desc")

    def test_approved_proposals_are_not_compacted(self):
        now = datetime.now(timezone.utc)
        big_text = "X" * 8000
        proposals = [
            {
                "id": "app_1",
                "video_id": "v1",
                "status": "approved_all",
                "created_at": (now - timedelta(days=45)).isoformat(),
                "applied_at": (now - timedelta(days=40)).isoformat(),
                "current": {"title": "Old", "description": big_text},
                "proposed": {"new_title": "New", "new_description": big_text},
            }
        ]
        stats = yca.prune_and_compact_proposals_for_size(proposals, max_bytes=100)
        self.assertEqual(stats["compacted"], 0)
        by_id = {p["id"]: p for p in proposals}
        self.assertEqual(by_id["app_1"]["current"]["description"], big_text)
        self.assertEqual(by_id["app_1"]["proposed"]["new_description"], big_text)
        self.assertIn("app_1", by_id)

    def test_prunes_old_closed_records_when_compaction_is_not_enough(self):
        now = datetime.now(timezone.utc)
        proposals = []
        for i in range(20):
            proposals.append({
                "id": f"old_{i}",
                "video_id": f"v_old_{i}",
                "status": "applied_all",
                "created_at": (now - timedelta(days=45)).isoformat(),
                "applied_at": (now - timedelta(days=40)).isoformat(),
                "current": {"title": f"Old {i}"},
                "proposed": {"new_title": f"New {i}"},
                "blob": "X" * 5000,
            })
        proposals.append({
            "id": "pending_1",
            "video_id": "v_pending",
            "status": "pending",
            "created_at": now.isoformat(),
            "proposed": {"new_title": "Keep"},
        })

        stats = yca.prune_and_compact_proposals_for_size(proposals, max_bytes=20_000)
        self.assertGreater(stats["pruned"], 0)
        self.assertLessEqual(stats["bytes_after"], 20_000)
        by_id = {p["id"]: p for p in proposals}
        self.assertIn("pending_1", by_id)
        self.assertNotIn("old_0", by_id)


if __name__ == "__main__":
    unittest.main()
