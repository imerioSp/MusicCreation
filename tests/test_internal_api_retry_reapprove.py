import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import internal_api
from api import webhook as wh

AUTH = {"X-Internal-Secret": "internal-test-secret"}


class TestReapproveProposal(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.item = {"id": "p1", "status": "error"}

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator([self.item])
        return result

    def _no_kv(self):
        return patch.object(internal_api.kv_store, "is_kv_configured", return_value=False)

    def test_reapprove_error_returns_to_pending_with_audit(self):
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            resp = self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["status"], "pending")
        self.assertEqual(data["from_status"], "error")
        self.assertFalse(data["already"])
        self.assertEqual(self.item["status"], "pending")
        self.assertEqual(self.item["audit_log"][-1]["action"], "reapprove")

    def test_reapprove_is_idempotent_when_already_pending(self):
        self.item = {"id": "p1", "status": "pending"}
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate") as m_mutate:
            resp = self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["data"]["already"])
        m_mutate.assert_not_called()

    def test_reapprove_rejects_published_state(self):
        self.item = {"id": "p1", "status": "applied"}
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate") as m_mutate:
            resp = self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 409)
        self.assertIn("invalid_state:applied", resp.get_json()["error"])
        m_mutate.assert_not_called()

    def test_reapprove_from_partial_archives_attempts_and_clears_active(self):
        self.item = {
            "id": "p1",
            "status": "partial",
            "eligible_platforms": ["tiktok", "instagram"],
            "last_outcomes": {"tiktok": "OK", "instagram": "errore: token scaduto"},
            "platform_attempts": {"instagram": {"state": "error", "detail": "token scaduto"}},
        }
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            resp = self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={"note": "nuovo token"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.item["status"], "pending")
        self.assertEqual(self.item["last_outcomes"], {})
        self.assertEqual(self.item["platform_attempts"], {})
        previous = self.item["previous_attempts"][-1]
        self.assertEqual(previous["from_status"], "partial")
        self.assertEqual(previous["note"], "nuovo token")
        self.assertEqual(previous["last_outcomes"]["tiktok"], "OK")
        self.assertEqual(previous["platform_attempts"]["instagram"]["state"], "error")

    def test_retry_after_reapprove_does_not_skip_platforms_for_old_outcomes(self):
        self.item = {
            "id": "p1",
            "status": "applied_with_errors",
            "eligible_platforms": ["tiktok", "instagram"],
            "last_outcomes": {"tiktok": "OK"},
            "platform_attempts": {"tiktok": {"state": "ok"}},
        }
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})

        # Stessa logica di skip del retry: gli esiti vecchi non devono escludere piattaforme.
        platforms = internal_api._item_platforms(self.item)
        outcomes = self.item["last_outcomes"]
        attempts = self.item["platform_attempts"]
        skipped = [
            plat for plat in platforms
            if internal_api._outcome_ok(outcomes.get(plat))
            or str((attempts.get(plat) or {}).get("state") or "") == "ok"
        ]
        self.assertEqual(platforms, ["tiktok", "instagram"])
        self.assertEqual(skipped, [])

    def test_reapprove_twice_keeps_one_history_entry(self):
        self.item = {
            "id": "p1",
            "status": "error",
            "last_outcomes": {"tiktok": "errore: timeout"},
        }
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})
            resp = self.client.post("/api/internal/social/proposals/p1/reapprove", headers=AUTH, json={})
        self.assertTrue(resp.get_json()["data"]["already"])
        self.assertEqual(len(self.item["previous_attempts"]), 1)


class TestRetryPerPlatform(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.item = {
            "id": "p2",
            "status": "partial",
            "eligible_platforms": ["tiktok", "instagram"],
            "last_outcomes": {"tiktok": "OK (Lun 14/12 19:30 CET)", "instagram": "errore: token scaduto"},
        }

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator([self.item])
        return result

    def _no_kv(self):
        return patch.object(internal_api.kv_store, "is_kv_configured", return_value=False)

    def _post(self, resp):
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", side_effect=resp) as m_post:
            out = self.client.post("/api/internal/social/proposals/p2/retry", headers=AUTH, json={})
        return out, m_post

    def test_retry_only_failed_platform_and_keeps_ok_state(self):
        out, m_post = self._post([MagicMock(status_code=204)])
        self.assertEqual(out.status_code, 200)
        data = out.get_json()["data"]
        self.assertEqual(data["platforms"], ["instagram"])
        self.assertEqual(data["skipped_platforms"], ["tiktok"])
        self.assertEqual(self.item["last_outcomes"]["tiktok"], "OK (Lun 14/12 19:30 CET)")
        self.assertEqual(self.item["platform_attempts"]["instagram"]["state"], "dispatching")
        self.assertEqual(self.item["audit_log"][-1]["action"], "retry")
        m_post.assert_called_once()
        self.assertEqual(m_post.call_args.kwargs["json"]["inputs"], {"proposal_id": "p2", "platforms": "instagram"})

    def test_retry_with_all_platforms_ok_returns_explicit_error_and_keeps_state(self):
        self.item["last_outcomes"] = {"tiktok": "OK", "instagram": "OK"}
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate") as m_mutate, \
             patch("api.webhook._http_post") as m_post:
            out = self.client.post("/api/internal/social/proposals/p2/retry", headers=AUTH, json={})
        self.assertEqual(out.status_code, 409)
        self.assertEqual(out.get_json()["error"], "no_candidates")
        m_post.assert_not_called()
        m_mutate.assert_not_called()
        self.assertNotIn("platform_attempts", self.item)
        self.assertNotIn("audit_log", self.item)

    def test_double_retry_does_not_dispatch_twice(self):
        out1, _ = self._post([MagicMock(status_code=204)])
        out2, m_post2 = self._post([])
        self.assertEqual(out1.status_code, 200)
        self.assertEqual(out2.status_code, 200)
        self.assertTrue(out2.get_json()["data"]["already"])
        m_post2.assert_not_called()

    def test_retry_dispatch_failure_restores_state_and_allows_retry(self):
        out1, _ = self._post([MagicMock(status_code=500)])
        self.assertEqual(out1.status_code, 502)
        self.assertEqual(self.item["platform_attempts"]["instagram"]["state"], "error")
        self.assertIn("HTTP 500", self.item["platform_attempts"]["instagram"]["detail"])
        self.assertTrue(self.item["last_outcomes"]["instagram"].startswith("errore:"))
        self.assertEqual(self.item["audit_log"][-1]["action"], "retry_failed")
        out2, m_post2 = self._post([MagicMock(status_code=204)])
        self.assertEqual(out2.status_code, 200)
        m_post2.assert_called_once()

    def test_retry_dispatch_failure_without_state_restore_reports_pending(self):
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch.object(internal_api, "_restore_retry_state", return_value=False), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=500)):
            out = self.client.post("/api/internal/social/proposals/p2/retry", headers=AUTH, json={})
        self.assertEqual(out.status_code, 502)
        self.assertTrue(out.get_json()["error"].startswith("dispatch_failed_state_pending:500"))

    def test_retry_without_platform_metadata_uses_generic_platform(self):
        self.item = {"id": "p3", "status": "error"}
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            out = self.client.post("/api/internal/social/proposals/p3/retry", headers=AUTH, json={})
        self.assertEqual(out.status_code, 200)
        self.assertEqual(out.get_json()["data"]["platforms"], ["all"])
        self.assertEqual(self.item["platform_attempts"]["all"]["state"], "dispatching")
        m_post.assert_called_once()

    def test_retry_rejects_unknown_platform(self):
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post") as m_post:
            out = self.client.post("/api/internal/social/proposals/p2/retry", headers=AUTH, json={"platforms": ["spotify"]})
        self.assertEqual(out.status_code, 400)
        self.assertIn("invalid_platforms:spotify", out.get_json()["error"])
        m_post.assert_not_called()

    def test_youtube_audit_apply_uses_target_id_and_apply_mode(self):
        self.item = {"id": "y2", "status": "pending"}
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            out = self.client.post("/api/internal/youtube/proposals/audit/y2/apply", headers=AUTH, json={})
        self.assertEqual(out.status_code, 200)
        self.assertEqual(m_post.call_args.kwargs["json"]["inputs"], {"target_id": "y2", "apply_mode": "all"})

    def test_youtube_audit_retry_maps_thumbnail_to_apply_mode(self):
        self.item = {
            "id": "y1",
            "status": "error",
            "eligible_platforms": ["thumbnail"],
            "last_outcomes": {},
        }
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate), \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            out = self.client.post("/api/internal/youtube/proposals/audit/y1/retry", headers=AUTH, json={})
        self.assertEqual(out.status_code, 200)
        self.assertEqual(m_post.call_args.kwargs["json"]["inputs"], {"target_id": "y1", "apply_mode": "thumb"})


class TestProposalPlatformView(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_list_exposes_platform_fields_expected_by_gui(self):
        items = [{
            "id": "s1",
            "status": "applied",
            "platform": "instagram",
            "platform_attempts": {"instagram": {"state": "ok", "detail": "pubblicato"}},
        }]
        with patch.object(internal_api, "_load_json", return_value=items):
            resp = self.client.get("/api/internal/social/proposals", headers=AUTH)
        self.assertEqual(resp.status_code, 200)
        item = resp.get_json()["data"]["items"][0]
        self.assertEqual(item["eligible_platforms"], ["instagram"])
        self.assertEqual(item["last_outcomes"]["instagram"], "OK pubblicato")


if __name__ == "__main__":
    unittest.main()
