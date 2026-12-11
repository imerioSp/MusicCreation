import os
import unittest
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import internal_api
from api import kv_store
from api import webhook as wh

AUTH = {"X-Internal-Secret": "internal-test-secret"}


class TestInternalApiStateAfterDispatch(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()

    def _no_kv(self):
        return patch.object(internal_api.kv_store, "is_kv_configured", return_value=False)

    def test_approve_dispatch_failure_does_not_persist_approved(self):
        with self._no_kv(), \
             patch.object(internal_api, "_get_idea", return_value={"id": "i1", "status": "pending", "prompt": "p"}), \
             patch("api.webhook.is_translation_idea", return_value=False), \
             patch("api.webhook.trigger_music_workflow", return_value=(False, "spim ai project")), \
             patch.object(internal_api, "update_history_and_get_idea") as m_update:
            resp = self.client.post("/api/internal/music/ideas/i1/approve", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 502)
        m_update.assert_not_called()

    def test_approve_persists_only_after_successful_dispatch(self):
        order = []

        def _dispatch(_idea):
            order.append("dispatch")
            return True, "spim ai project"

        def _persist(_idea_id, _status):
            order.append("persist")
            return {"id": "i1", "status": "approved"}, False

        with self._no_kv(), \
             patch.object(internal_api, "_get_idea", return_value={"id": "i1", "status": "pending", "prompt": "p"}), \
             patch("api.webhook.is_translation_idea", return_value=False), \
             patch("api.webhook.trigger_music_workflow", side_effect=_dispatch), \
             patch.object(internal_api, "update_history_and_get_idea", side_effect=_persist):
            resp = self.client.post("/api/internal/music/ideas/i1/approve", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(order, ["dispatch", "persist"])

    def test_apply_proposal_dispatch_failure_does_not_mutate_status(self):
        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", return_value={"id": "p1", "status": "pending"}), \
             patch.object(internal_api, "_mutate") as m_mutate, \
             patch("api.webhook._http_post", return_value=MagicMock(status_code=500)):
            item, already, err = internal_api._apply_proposal("u", "p1", "apply", "social", "https://dispatch")
        self.assertEqual(item["status"], "pending")
        self.assertFalse(already)
        self.assertTrue(str(err).startswith("dispatch_failed"))
        m_mutate.assert_not_called()

    def test_apply_proposal_mutates_only_after_successful_dispatch(self):
        order = []

        def _post(*_a, **_k):
            order.append("dispatch")
            return MagicMock(status_code=204)

        def _mutate(*_a, **_k):
            order.append("persist")
            return {"id": "p1", "status": "approved"}, False

        with self._no_kv(), \
             patch.object(internal_api, "_get_proposal", return_value={"id": "p1", "status": "pending"}), \
             patch.object(internal_api, "_mutate", side_effect=_mutate), \
             patch("api.webhook._http_post", side_effect=_post):
            item, already, err = internal_api._apply_proposal("u", "p1", "apply", "social", "https://dispatch")
        self.assertIsNone(err)
        self.assertFalse(already)
        self.assertEqual(item["status"], "approved")
        self.assertEqual(order, ["dispatch", "persist"])


class TestInternalApiIdempotency(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()

    def _no_kv(self):
        return patch.object(internal_api.kv_store, "is_kv_configured", return_value=False)

    def test_double_generate_dispatches_once(self):
        with self._no_kv(), patch("api.webhook.trigger_music_workflow", return_value=(True, "spim ai project")) as m_disp:
            r1 = self.client.post("/api/internal/music/generate", headers=AUTH, json={"prompt": "beat fresco"})
            r2 = self.client.post("/api/internal/music/generate", headers=AUTH, json={"prompt": "beat fresco"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.get_json()["data"]["already"])
        self.assertEqual(m_disp.call_count, 1)

    def test_failed_generate_releases_claim_for_retry(self):
        with self._no_kv(), patch("api.webhook.trigger_music_workflow", side_effect=[(False, "x"), (True, "x")]) as m_disp:
            r1 = self.client.post("/api/internal/music/generate", headers=AUTH, json={"prompt": "retry me"})
            r2 = self.client.post("/api/internal/music/generate", headers=AUTH, json={"prompt": "retry me"})
        self.assertEqual(r1.status_code, 502)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(m_disp.call_count, 2)

    def test_double_release_launch_dispatches_once(self):
        with self._no_kv(), patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            r1 = self.client.post("/api/internal/releases/rel_1/launch", headers=AUTH, json={})
            r2 = self.client.post("/api/internal/releases/rel_1/launch", headers=AUTH, json={})
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r2.get_json()["data"]["already"])
        self.assertEqual(m_post.call_count, 1)

    def test_double_youtube_audit_dispatches_once(self):
        with self._no_kv(), patch("api.webhook._http_post", return_value=MagicMock(status_code=204)) as m_post:
            r1 = self.client.post("/api/internal/youtube/audit/run", headers=AUTH, json={})
            r2 = self.client.post("/api/internal/youtube/audit/run", headers=AUTH, json={})
        self.assertEqual(r1.status_code, 200)
        self.assertTrue(r2.get_json()["data"]["already"])
        self.assertEqual(m_post.call_count, 1)

    def test_client_idempotency_key_separates_requests(self):
        with self._no_kv(), patch("api.webhook.trigger_music_workflow", return_value=(True, "spim ai project")) as m_disp:
            h1 = dict(AUTH, **{"Idempotency-Key": "k1"})
            h2 = dict(AUTH, **{"Idempotency-Key": "k2"})
            self.client.post("/api/internal/music/generate", headers=h1, json={"prompt": "same"})
            self.client.post("/api/internal/music/generate", headers=h2, json={"prompt": "same"})
        self.assertEqual(m_disp.call_count, 2)


class TestKvAtomicPrimitives(unittest.TestCase):
    def test_set_nx_uses_atomic_nx_ex_and_delete(self):
        with patch.dict(
            os.environ,
            {"UPSTASH_REDIS_REST_URL": "https://demo.upstash.io", "UPSTASH_REDIS_REST_TOKEN": "tok123"},
            clear=False,
        ):
            fake_post = MagicMock()
            fake_post.raise_for_status = MagicMock()
            fake_post.json.return_value = {"result": "OK"}
            with patch.object(kv_store._KV_SESSION, "post", return_value=fake_post) as m_post:
                self.assertTrue(kv_store.kv_set_nx_json("mc:key", {"x": 1}, 60))
                self.assertTrue(kv_store.kv_delete("mc:key"))
        first_cmd = m_post.call_args_list[0].kwargs["json"]
        self.assertEqual(first_cmd[:4], ["SET", "mc:key", '{"x":1}', "NX"])
        self.assertEqual(first_cmd[4:], ["EX", 60])
        self.assertEqual(m_post.call_args_list[1].kwargs["json"], ["DEL", "mc:key"])


if __name__ == "__main__":
    unittest.main()
