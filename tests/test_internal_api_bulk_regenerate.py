import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import internal_api
from api import webhook as wh

AUTH = {"X-Internal-Secret": "internal-test-secret"}


class TestBulkProposalActions(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.items = [
            {"id": "p1", "status": "pending", "title": "Uno"},
            {"id": "p2", "status": "pending", "title": "Due"},
        ]

    def _get(self, _url, proposal_id):
        return next((item for item in self.items if item.get("id") == proposal_id), None)

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator(self.items)
        return result

    def _post(self, body):
        return self.client.post(
            "/api/internal/social/proposals/bulk", headers=AUTH, json=body
        )

    def test_bulk_apply_dispatches_once_per_item_and_is_idempotent(self):
        body = {"action": "apply", "ids": ["p1", "p1", "p2"], "confirm": True}
        with patch.object(internal_api, "_get_proposal", side_effect=self._get), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            first = self._post(body)
            second = self._post(body)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(m_post.call_count, 2)
        results = first.get_json()["data"]["results"]
        self.assertEqual([r["id"] for r in results], ["p1", "p2"])
        self.assertTrue(all(r["ok"] for r in results))
        second_results = second.get_json()["data"]["results"]
        self.assertTrue(all(r["already"] for r in second_results))

    def test_bulk_requires_confirmation(self):
        resp = self._post({"action": "ignore", "ids": ["p1"]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "confirmation_required")

    def test_bulk_rejects_unknown_action(self):
        resp = self._post({"action": "delete", "ids": ["p1"], "confirm": True})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "unknown_action")

    def test_bulk_rejects_republish_not_supported(self):
        # Il republish resta disponibile solo sull'endpoint singolo, non nel bulk.
        resp = self._post({"action": "republish", "ids": ["p1"], "confirm": True})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "unknown_action")

    def test_bulk_rejects_missing_ids(self):
        resp = self._post({"action": "ignore", "confirm": True})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "missing_ids")

    def test_bulk_rejects_too_many_ids(self):
        resp = self._post({
            "action": "ignore",
            "ids": [f"p{i}" for i in range(internal_api._BULK_MAX + 1)],
            "confirm": True,
        })
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(resp.get_json()["error"].startswith("too_many_ids"))

    def test_bulk_continues_after_item_error(self):
        with patch.object(
            internal_api,
            "_apply_proposal",
            side_effect=[Exception("boom"), (self.items[1], False, None)],
        ):
            results = internal_api._bulk_proposal_action(
                "url", ["p1", "p2"], "ignore", "social", None, {}
            )
        self.assertFalse(results[0]["ok"])
        self.assertIn("boom", results[0]["error"])
        self.assertTrue(results[1]["ok"])

    def test_bulk_reapprove_uses_reapprove_handler(self):
        with patch.object(
            internal_api,
            "_reapprove_proposal",
            return_value=({"id": "p1", "status": "pending"}, False, None, "error"),
        ) as m_reapprove:
            resp = self._post({"action": "reapprove", "ids": ["p1"], "confirm": True})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(m_reapprove.call_count, 1)
        results = resp.get_json()["data"]["results"]
        self.assertTrue(results[0]["ok"])
        self.assertEqual(results[0]["id"], "p1")

    def test_bulk_unknown_action_does_not_fall_back_to_reapprove(self):
        with patch.object(internal_api, "_reapprove_proposal") as m_reapprove:
            results = internal_api._bulk_proposal_action(
                "url", ["p1"], "delete", "social", None, {}
            )
        m_reapprove.assert_not_called()
        self.assertEqual(results[0]["error"], "unsupported_action")
        self.assertFalse(results[0]["ok"])

    def test_youtube_bulk_uses_kind_mapping(self):
        with patch.object(internal_api, "_bulk_proposal_action", return_value=[]) as m_bulk:
            resp = self.client.post(
                "/api/internal/youtube/proposals/audit/bulk",
                headers=AUTH,
                json={"action": "ignore", "ids": ["y1"], "confirm": True},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(m_bulk.call_args.args[2], "ignore")

    def test_youtube_bulk_rejects_unknown_kind(self):
        resp = self.client.post(
            "/api/internal/youtube/proposals/nope/bulk",
            headers=AUTH,
            json={"action": "ignore", "ids": ["y1"], "confirm": True},
        )
        self.assertEqual(resp.status_code, 400)


class TestYouTubeBulkGuiContract(unittest.TestCase):
    """Contratto usato dalla route web della GUI: {action, ids} -> {ok, applied, ignored}."""

    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.items = [
            {"id": "y1", "status": "pending", "title": "Uno"},
            {"id": "y2", "status": "pending", "title": "Due"},
        ]

    def _get(self, _url, proposal_id):
        return next((item for item in self.items if item.get("id") == proposal_id), None)

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator(self.items)
        return result

    def _post(self, body):
        return self.client.post(
            "/api/internal/youtube/proposals/audit/bulk", headers=AUTH, json=body
        )

    def test_apply_without_confirm_returns_applied_count(self):
        with patch.object(internal_api, "_get_proposal", side_effect=self._get), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            resp = self._post({"action": "apply", "ids": ["y1", "y1", "y2"]})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIs(data["ok"], True)
        self.assertEqual(data["applied"], 2)
        self.assertEqual(data["ignored"], 0)
        self.assertEqual(data["requested"], 2)
        self.assertEqual(m_post.call_count, 2)

    def test_ignore_returns_ignored_count(self):
        with patch.object(internal_api, "_get_proposal", side_effect=self._get), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)):
            resp = self._post({"action": "ignore", "ids": ["y1", "y2"]})
        data = resp.get_json()
        self.assertEqual(data["applied"], 0)
        self.assertEqual(data["ignored"], 2)

    def test_counts_only_successful_items(self):
        with patch.object(
            internal_api,
            "_apply_proposal",
            side_effect=[Exception("boom"), (self.items[1], False, None)],
        ):
            resp = self._post({"action": "ignore", "ids": ["y1", "y2"]})
        data = resp.get_json()
        self.assertEqual(data["ignored"], 1)
        self.assertFalse(data["results"][0]["ok"])
        self.assertTrue(data["results"][1]["ok"])

    def test_explicit_refused_confirm_is_rejected(self):
        resp = self._post({"action": "ignore", "ids": ["y1"], "confirm": False})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "confirmation_required")

    def test_rejects_unknown_action(self):
        resp = self._post({"action": "delete", "ids": ["y1"]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "unknown_action")

    def test_rejects_missing_ids(self):
        resp = self._post({"action": "ignore"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "missing_ids")

    def test_requires_internal_secret(self):
        resp = self.client.post(
            "/api/internal/youtube/proposals/audit/bulk",
            json={"action": "ignore", "ids": ["y1"]},
        )
        self.assertEqual(resp.status_code, 401)


class TestCommentRegenerate(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.items = [{
            "id": "c1",
            "status": "pending",
            "reply_text": "vecchia bozza",
            "original_comment": "che software usi?",
            "audit_log": [],
        }]

    def _fake_mutate(self, _comment_id, mutator, _msg):
        result, _changed = mutator(self.items)
        return result

    def _post(self, body=None, status_code=204):
        with patch.object(internal_api, "_comment_items", return_value=self.items), \
             patch.object(internal_api, "_mutate_comment", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=status_code)) as m_post:
            resp = self.client.post(
                "/api/internal/comments/c1/regenerate",
                headers=AUTH,
                json=body if body is not None else {"confirm": True},
            )
        return resp, m_post

    def test_regenerate_requests_and_dispatches(self):
        resp, m_post = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self.items[0]["regenerate_requested"])
        self.assertEqual(self.items[0]["audit_log"][-1]["action"], "regenerate")
        m_post.assert_called_once()

    def test_regenerate_twice_is_idempotent(self):
        self._post()
        resp, m_post = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["data"]["already"])
        m_post.assert_not_called()

    def test_regenerate_requires_confirmation(self):
        resp, m_post = self._post(body={})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "confirmation_required")
        m_post.assert_not_called()

    def test_regenerate_rejects_approved_or_sent(self):
        self.items[0]["status"] = "sent"
        resp, m_post = self._post()
        self.assertEqual(resp.status_code, 409)
        self.assertIn("invalid_state:sent", resp.get_json()["error"])
        m_post.assert_not_called()

    def test_regenerate_dispatch_failure_reports_error(self):
        resp, _ = self._post(status_code=500)
        self.assertEqual(resp.status_code, 502)
        self.assertTrue(resp.get_json()["error"].startswith("dispatch_failed:500"))


if __name__ == "__main__":
    unittest.main()
