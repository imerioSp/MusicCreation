import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["TESTING"] = "1"

import audit_cooldown
import drive_social_audit as dsa
import scheduled_posts_audit as spa
import yt_catalog_audit as yca


class TestAuditModifiedCooldown7d(unittest.TestCase):
    def test_minimum_cooldown_is_always_at_least_7_days(self):
        self.assertEqual(audit_cooldown.get_modified_cooldown_days(2), 7.0)
        self.assertEqual(audit_cooldown.get_modified_cooldown_days(7), 7.0)
        self.assertEqual(audit_cooldown.get_modified_cooldown_days(14), 14.0)

    def test_extract_modified_ids_blocks_under_7d_and_allows_over_7d(self):
        now = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
        recent_iso = (now - timedelta(days=6, hours=20)).isoformat()
        old_iso = (now - timedelta(days=7, hours=2)).isoformat()

        records = [
            {"video_id": "vid_recent", "status": "applied_all", "applied_at": recent_iso},
            {"video_id": "vid_old", "status": "applied_all", "applied_at": old_iso},
            {"video_id": "vid_rejected", "status": "rejected", "applied_at": recent_iso},
            {
                "id": "pl_1",
                "status": "applied",
                "applied_at": recent_iso,
                "plan": {
                    "add_to_existing": [{"playlist_id": "PL1", "video_id": "vid_pl_recent"}],
                    "new_playlists": [{"title": "Mix", "video_ids": ["vid_pl_new"]}],
                },
            },
            {
                "id": "sch_1",
                "status": "applied",
                "applied_at": recent_iso,
                "items": [{"video_id": "vid_sch_recent"}],
            },
            {"target_id": "post_resched_recent", "status": "rescheduled", "applied_at": recent_iso},
        ]

        blocked = audit_cooldown.extract_modified_ids(records, now_utc=now)
        self.assertIn("vid_recent", blocked)
        self.assertIn("vid_pl_recent", blocked)
        self.assertIn("vid_pl_new", blocked)
        self.assertIn("vid_sch_recent", blocked)
        self.assertIn("post_resched_recent", blocked)
        self.assertNotIn("vid_old", blocked)
        self.assertNotIn("vid_rejected", blocked)

    def test_yt_catalog_blocks_old_proposal_that_was_recently_applied(self):
        now = datetime.now(timezone.utc)
        proposals = [
            {
                "id": "b1_vidA",
                "video_id": "vidA",
                "status": "applied_meta",
                "created_at": (now - timedelta(days=20)).isoformat(),
                "applied_at": (now - timedelta(days=2)).isoformat(),
            },
            {
                "id": "b1_vidB",
                "video_id": "vidB",
                "status": "applied_meta",
                "created_at": (now - timedelta(days=20)).isoformat(),
                "applied_at": (now - timedelta(days=10)).isoformat(),
            },
        ]
        blocked = yca.get_recently_proposed_video_ids(proposals, cooldown_days=7)
        self.assertIn("vidA", blocked)
        self.assertNotIn("vidB", blocked)

    def test_scheduled_posts_skips_recently_modified_while_preserving_its_slot(self):
        now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
        items = [
            {
                "platform": "instagram",
                "channel": "spim",
                "artist": "spim ai project",
                "target_id": "post_mod",
                "title": "Post gia riprogrammato",
                "current_at": "2026-12-03T18:00:00Z",
            },
            {
                "platform": "instagram",
                "channel": "spim",
                "artist": "spim ai project",
                "target_id": "post_new",
                "title": "Post nuovo in conflitto",
                "current_at": "2026-12-03T20:00:00Z",
            },
        ]
        props = spa.compute_reschedule_proposals(
            items,
            now_utc=now,
            skip_target_ids={"post_mod"},
        )
        self.assertEqual([p["target_id"] for p in props], ["post_new"])
        self.assertTrue(props[0]["has_gap_conflict"])

    def test_drive_keyboard_does_not_write_skip_button_to_proposals_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            orig = dsa.PROPOSALS_FILE
            p_file = Path(tmp) / "drive_social_proposals.json"
            try:
                dsa.PROPOSALS_FILE = str(p_file)
                kb = dsa.build_proposal_keyboard("drv_1", ["tiktok", "youtube_short"])
                self.assertIn("inline_keyboard", kb)
                self.assertFalse(p_file.exists())
            finally:
                dsa.PROPOSALS_FILE = orig


if __name__ == "__main__":
    unittest.main()
