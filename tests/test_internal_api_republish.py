import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import internal_api
from api import webhook as wh

AUTH = {"X-Internal-Secret": "internal-test-secret"}


class TestRepublishProposal(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()
        self.items = [{
            "id": "p1",
            "status": "applied",
            "title": "Risposta pubblicata",
            "platform": "instagram",
            "dedup_key": "social-1",
            "last_outcomes": {"instagram": "OK pubblicato"},
            "platform_attempts": {"instagram": {"state": "ok", "detail": "pubblicato"}},
            "applied_at": "2026-12-15T10:00:00Z",
            "audit_log": [{"action": "apply"}],
        }]

    def _current(self, *_a):
        return next((item for item in self.items if item.get("id") == "p1"), None)

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator(self.items)
        return result

    def _post(self, path="/api/internal/social/proposals/p1/republish", body=None):
        with patch.object(internal_api, "_get_proposal", side_effect=self._current), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            return self.client.post(path, headers=AUTH, json=body if body is not None else {"confirm": True})

    def test_republish_applied_creates_pending_duplicate(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertFalse(data["already"])
        self.assertEqual(data["status"], "pending")
        self.assertEqual(data["from_status"], "applied")

        original = next(item for item in self.items if item["id"] == "p1")
        duplicate = next(item for item in self.items if item["id"] == original["republished_to"])
        self.assertNotEqual(duplicate["id"], "p1")
        self.assertEqual(duplicate["status"], "pending")
        self.assertEqual(duplicate["republished_from"], "p1")
        self.assertNotIn("last_outcomes", duplicate)
        self.assertNotIn("platform_attempts", duplicate)
        self.assertNotEqual(duplicate["dedup_key"], "social-1")
        # L'originale resta pubblicata e conserva i suoi esiti.
        self.assertEqual(original["status"], "applied")
        self.assertEqual(original["last_outcomes"], {"instagram": "OK pubblicato"})
        self.assertEqual(original["audit_log"][-1]["action"], "republish")

    def test_republish_twice_is_idempotent(self):
        first = self._post().get_json()["data"]
        second = self._post().get_json()["data"]
        self.assertTrue(second["already"])
        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(self.items), 2)

    def test_republish_requires_explicit_confirmation(self):
        resp = self._post(body={})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["error"], "confirmation_required")
        self.assertEqual(len(self.items), 1)
        self.assertNotIn("republished_to", self.items[0])

    def test_republish_rejects_non_published_state(self):
        self.items[0]["status"] = "pending"
        resp = self._post()
        self.assertEqual(resp.status_code, 409)
        self.assertIn("invalid_state:pending", resp.get_json()["error"])
        self.assertEqual(len(self.items), 1)

    def test_republish_youtube_route_creates_duplicate(self):
        self.items[0].update({"id": "y1", "status": "sent", "kind": "audit"})
        with patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.items[0]), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            resp = self.client.post(
                "/api/internal/youtube/proposals/audit/y1/republish",
                headers=AUTH,
                json={"confirm": True},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["from_status"], "sent")
        self.assertEqual(len(self.items), 2)
        self.assertEqual(self.items[0]["status"], "sent")


if __name__ == "__main__":
    unittest.main()
