import unittest
from unittest.mock import patch

import social_audit as sa


class TestSocialAudit24hReschedule(unittest.TestCase):
    @patch("smart_scheduler.compute_best_schedule")
    def test_reschedules_posts_closer_than_24_hours_and_keeps_spaced_posts(self, mock_sched):
        mock_sched.return_value = ("2026-12-03T18:00:00Z", "Gio 03/12 19:00 CET")

        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z", "text": "Post 1"},
            {"post_id": "p_too_soon", "due_at": "2026-12-02T06:00:00Z", "text": "Post 2 (solo 12h dopo)"},
            {"post_id": "p_ok_later", "due_at": "2026-12-06T18:00:00Z", "text": "Post 3"},
        ]
        applied_calls = []

        def _fake_update(pid: str, new_iso: str):
            applied_calls.append((pid, new_iso))
            return True, new_iso

        actions = sa.enforce_24h_gap_on_scheduled_posts(
            posts,
            artist="spim ai project",
            platform="instagram",
            market="Italian",
            min_gap_hours=24.0,
            update_fn=_fake_update,
        )

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["post_id"], "p_too_soon")
        self.assertEqual(actions[0]["new_due_at"], "2026-12-03T18:00:00Z")
        self.assertEqual(applied_calls, [("p_too_soon", "2026-12-03T18:00:00Z")])
        self.assertEqual(posts[1]["due_at"], "2026-12-03T18:00:00Z")
        self.assertEqual(posts[1]["previous_due_at"], "2026-12-02T06:00:00Z")


if __name__ == "__main__":
    unittest.main()
