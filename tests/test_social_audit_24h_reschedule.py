import unittest
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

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

        booked = mock_sched.call_args.kwargs["booked_datetimes_utc"]
        self.assertNotIn(
            sa.smart_scheduler.parse_utc_iso("2026-12-02T06:00:00Z"),
            booked,
        )

    @patch("smart_scheduler.compute_best_schedule")
    def test_falls_back_when_scheduler_returns_slot_too_close(self, mock_sched):
        mock_sched.return_value = ("2026-12-02T07:00:00Z", "Mer 02/12 08:00 CET")
        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z"},
            {"post_id": "p_too_soon", "due_at": "2026-12-02T06:00:00Z"},
        ]
        applied_calls = []

        def _fake_update(pid: str, new_iso: str):
            applied_calls.append((pid, new_iso))
            return True, new_iso

        actions = sa.enforce_24h_gap_on_scheduled_posts(posts, update_fn=_fake_update)

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["new_due_at"], "2026-12-02T18:00:00Z")
        self.assertEqual(applied_calls, [("p_too_soon", "2026-12-02T18:00:00Z")])

    @patch("smart_scheduler.compute_best_schedule", side_effect=RuntimeError("boom"))
    def test_falls_back_when_scheduler_raises(self, mock_sched):
        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z"},
            {"post_id": "p_too_soon", "due_at": "2026-12-02T06:00:00Z"},
        ]
        applied_calls = []

        def _fake_update(pid: str, new_iso: str):
            applied_calls.append((pid, new_iso))
            return True, new_iso

        actions = sa.enforce_24h_gap_on_scheduled_posts(posts, update_fn=_fake_update)

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["new_due_at"], "2026-12-02T18:00:00Z")
        self.assertEqual(applied_calls, [("p_too_soon", "2026-12-02T18:00:00Z")])

    @patch("smart_scheduler.compute_best_schedule")
    def test_reports_failed_update_without_mutating_post(self, mock_sched):
        mock_sched.return_value = ("2026-12-03T18:00:00Z", "Gio 03/12 19:00 CET")
        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z"},
            {"post_id": "p_too_soon", "due_at": "2026-12-02T06:00:00Z"},
        ]

        actions = sa.enforce_24h_gap_on_scheduled_posts(
            posts,
            update_fn=lambda _pid, _iso: (False, "errore buffer"),
        )

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["status"], "failed:errore buffer")
        self.assertEqual(posts[1]["due_at"], "2026-12-02T06:00:00Z")
        self.assertNotIn("previous_due_at", posts[1])

    def test_returns_empty_with_less_than_two_dated_posts(self):
        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z"},
            {"post_id": "p_no_date", "due_at": ""},
        ]
        self.assertEqual(sa.enforce_24h_gap_on_scheduled_posts(posts), [])

    @patch("social_audit.nb.buffer_graphql")
    def test_update_buffer_post_due_at_rejects_empty_response(self, mock_gql):
        mock_gql.return_value = {"updatePost": {}}
        ok, detail = sa._update_buffer_post_due_at("p_1", "2026-12-03T18:00:00Z")
        self.assertFalse(ok)
        self.assertIn("vuota", detail)

    @patch("social_audit.nb.buffer_graphql")
    def test_update_buffer_post_due_at_sends_edit_post_with_due_at(self, mock_gql):
        mock_gql.return_value = {"editPost": {"post": {"id": "p_1", "dueAt": "2026-12-03T18:00:00Z"}}}
        ok, detail = sa._update_buffer_post_due_at("p_1", "2026-12-03T18:00:00Z")
        self.assertTrue(ok)
        self.assertEqual(detail, "2026-12-03T18:00:00Z")
        mutation, variables = mock_gql.call_args.args
        self.assertIn("editPost", mutation)
        self.assertIn("EditPostInput", mutation)
        self.assertEqual(variables, {"input": {"id": "p_1", "dueAt": "2026-12-03T18:00:00Z"}})

    @patch("social_audit.nb.buffer_graphql")
    def test_update_buffer_post_due_at_falls_back_to_update_post(self, mock_gql):
        mock_gql.side_effect = [
            RuntimeError("editPost non disponibile"),
            {"updatePost": {"post": {"id": "p_1", "dueAt": "2026-12-03T18:00:00Z"}}},
        ]
        ok, _detail = sa._update_buffer_post_due_at("p_1", "2026-12-03T18:00:00Z")
        self.assertTrue(ok)
        self.assertEqual(mock_gql.call_count, 2)
        self.assertIn("updatePost", mock_gql.call_args.args[0])

    @patch("smart_scheduler.compute_best_schedule", side_effect=RuntimeError("boom"))
    def test_fallback_avoids_collision_with_later_booked_post(self, mock_sched):
        posts = [
            {"post_id": "p_base", "due_at": "2026-12-01T18:00:00Z"},
            {"post_id": "p_too_soon", "due_at": "2026-12-02T06:00:00Z"},
            {"post_id": "p_later", "due_at": "2026-12-02T18:00:00Z"},
        ]

        def _fake_update(pid: str, new_iso: str):
            return True, new_iso

        actions = sa.enforce_24h_gap_on_scheduled_posts(posts, update_fn=_fake_update)

        first = next(a for a in actions if a["post_id"] == "p_too_soon")
        self.assertNotEqual(first["new_due_at"], "2026-12-02T18:00:00Z")
        booked = [sa.smart_scheduler.parse_utc_iso(p["due_at"]) for p in posts]
        for i in range(len(booked)):
            for j in range(i + 1, len(booked)):
                self.assertGreaterEqual(abs((booked[i] - booked[j]).total_seconds()), 24 * 3600)

    def test_update_buffer_post_due_at_rejects_missing_inputs(self):
        ok, detail = sa._update_buffer_post_due_at("", "2026-12-03T18:00:00Z")
        self.assertFalse(ok)
        self.assertIn("mancante", detail)


if __name__ == "__main__":
    unittest.main()
