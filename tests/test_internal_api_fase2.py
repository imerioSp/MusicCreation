"""Contratti backend fase 2: cursor/archivio, commenti, nota reapprove, retry."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import internal_api
from api import webhook as wh

AUTH = {"X-Internal-Secret": "internal-test-secret"}


def _no_kv():
    return patch.object(internal_api.kv_store, "is_kv_configured", return_value=False)


class TestCursorArchive(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()
        self.items = [
            {"id": f"p{i}", "status": "pending" if i % 2 else "applied", "title": f"Titolo {i}", "platform": "instagram"}
            for i in range(1, 251)
        ]

    def test_social_cursor_pages_through_archive_beyond_old_cap(self):
        with patch.object(internal_api, "_load_json", return_value=list(reversed(self.items))):
            first = self.client.get("/api/internal/social/proposals?limit=200", headers=AUTH).get_json()["data"]
            self.assertEqual(len(first["items"]), 200)
            self.assertEqual(first["total"], 250)
            self.assertTrue(first["has_more"])
            second = self.client.get(
                f"/api/internal/social/proposals?limit=200&cursor={first['next_cursor']}", headers=AUTH
            ).get_json()["data"]
        self.assertEqual(len(second["items"]), 50)
        self.assertFalse(second["has_more"])
        self.assertEqual(second["next_cursor"], "")
        # Nessuna sovrapposizione e archivio completo oltre il vecchio cap 200.
        ids = {x["id"] for x in first["items"]} | {x["id"] for x in second["items"]}
        self.assertEqual(ids, {x["id"] for x in self.items})

    def test_social_filters_status_platform_and_text(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            data = self.client.get(
                "/api/internal/social/proposals?status=applied&platform=instagram&q=Titolo%2042",
                headers=AUTH,
            ).get_json()["data"]
        self.assertEqual([x["id"] for x in data["items"]], ["p42"])

    def test_social_filters_period(self):
        timed = [
            {"id": "old", "status": "applied", "created_at": "2026-01-01T10:00:00Z"},
            {"id": "new", "status": "applied", "created_at": "2026-12-01T10:00:00Z"},
        ]
        with patch.object(internal_api, "_load_json", return_value=timed):
            data = self.client.get(
                "/api/internal/social/proposals?from=2026-11-01&to=2026-12-31", headers=AUTH
            ).get_json()["data"]
        self.assertEqual([x["id"] for x in data["items"]], ["new"])

    def test_music_ideas_honours_cursor(self):
        ideas = [{"id": f"i{i}", "title": f"Idea {i}", "status": "approved"} for i in range(1, 6)]
        with patch.object(internal_api, "_load_json", return_value=ideas):
            first = self.client.get("/api/internal/music/ideas?limit=2", headers=AUTH).get_json()["data"]
            second = self.client.get(
                f"/api/internal/music/ideas?limit=2&cursor={first['next_cursor']}", headers=AUTH
            ).get_json()["data"]
        self.assertEqual([x["id"] for x in first["items"]], ["i5", "i4"])
        self.assertEqual([x["id"] for x in second["items"]], ["i3", "i2"])

    def test_invalid_cursor_falls_back_to_first_page(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            data = self.client.get("/api/internal/social/proposals?cursor=non-valido", headers=AUTH).get_json()["data"]
        self.assertEqual(data["items"][0]["id"], "p250")


class TestLegacyListDefaults(unittest.TestCase):
    """Le liste legacy non devono tornare a 50 elementi per effetto del cursor."""

    def setUp(self):
        self.client = wh.app.test_client()
        self.many = [
            {"id": f"x{i}", "status": "applied", "title": f"Item {i}", "platform": "instagram",
             "youtube_url": "https://youtu.be/x", "created_at": "2026-12-01T10:00:00Z"}
            for i in range(60)
        ]

    def test_social_default_returns_all(self):
        with patch.object(internal_api, "_load_json", return_value=self.many):
            data = self.client.get("/api/internal/social/proposals", headers=AUTH).get_json()["data"]
        self.assertEqual(len(data["items"]), 60)
        self.assertFalse(data["has_more"])

    def test_youtube_default_returns_all(self):
        with patch.object(internal_api, "_load_json", return_value=self.many):
            data = self.client.get("/api/internal/youtube/proposals/audit", headers=AUTH).get_json()["data"]
        self.assertEqual(len(data["items"]), 60)

    def test_releases_default_returns_all(self):
        with patch.object(internal_api, "_load_json", return_value=self.many):
            data = self.client.get("/api/internal/releases", headers=AUTH).get_json()["data"]
        self.assertEqual(len(data["items"]), 60)

    def test_releases_expose_release_status_and_platforms(self):
        items = [{
            "id": "r1",
            "title": "Brano",
            "status": "released",
            "youtube_url": "https://youtu.be/x",
            "release_status": "partial",
            "release_platforms": {"youtube": {"state": "ok"}, "instagram": {"state": "error"}},
            "release_updated_at": "2026-12-16T10:00:00Z",
        }]
        with patch.object(internal_api, "_load_json", return_value=items):
            data = self.client.get("/api/internal/releases", headers=AUTH).get_json()["data"]
        release = data["items"][0]
        self.assertEqual(release["release_status"], "partial")
        self.assertEqual(release["release_platforms"]["instagram"]["state"], "error")
        self.assertEqual(release["release_updated_at"], "2026-12-16T10:00:00Z")

    def test_curators_default_returns_all(self):
        with patch.object(internal_api, "_load_json", return_value=self.many):
            data = self.client.get("/api/internal/curators", headers=AUTH).get_json()["data"]
        self.assertEqual(len(data["items"]), 60)

    def test_explicit_limit_still_paginates(self):
        with patch.object(internal_api, "_load_json", return_value=self.many):
            data = self.client.get("/api/internal/social/proposals?limit=10", headers=AUTH).get_json()["data"]
        self.assertEqual(len(data["items"]), 10)
        self.assertTrue(data["has_more"])


class TestReapproveNote(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.item = {"id": "p1", "status": "ignored"}

    def _fake_mutate(self, _url, mutator, _msg):
        result, _changed = mutator([self.item])
        return result

    def test_pending_is_noop_with_already_true_for_youtube(self):
        self.item = {"id": "y1", "status": "pending"}
        with _no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate") as m_mutate:
            resp = self.client.post("/api/internal/youtube/proposals/audit/y1/reapprove", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertTrue(data["already"])
        self.assertEqual(data["status"], "pending")
        m_mutate.assert_not_called()

    def test_note_is_saved_and_traced_in_audit(self):
        with _no_kv(), \
             patch.object(internal_api, "_get_proposal", side_effect=lambda *_a: self.item), \
             patch.object(internal_api, "_mutate", side_effect=self._fake_mutate):
            resp = self.client.post(
                "/api/internal/social/proposals/p1/reapprove",
                headers=AUTH,
                json={"note": "caption corretta, ripubblicare"},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["status"], "pending")
        self.assertEqual(data["note"], "caption corretta, ripubblicare")
        self.assertEqual(self.item["reapproved_note"], "caption corretta, ripubblicare")
        self.assertEqual(self.item["audit_log"][-1]["detail"], "caption corretta, ripubblicare")


class TestCommentsInbox(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()
        self.items = [
            {"id": "c1", "status": "pending", "platform": "youtube", "channel": "channel_a", "category": "question", "author": "@a", "original_comment": "che software usi?", "reply_text": "FL Studio", "timestamp": 1700000000},
            {"id": "c2", "status": "discarded", "platform": "tiktok", "channel": "channel_b", "category": "hype_feedback", "author": "@b", "original_comment": "grande!", "reply_text": "grazie", "timestamp": 1700000100},
            {"id": "c3", "status": "pending", "platform": "instagram", "channel": "channel_a", "category": "spam_bot", "author": "@c", "original_comment": "visita il mio canale", "reply_text": "", "timestamp": 1700000200},
        ]

    def test_list_filters_and_paginates(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            by_platform = self.client.get("/api/internal/comments?platform=youtube", headers=AUTH).get_json()["data"]
            page = self.client.get("/api/internal/comments?limit=2", headers=AUTH).get_json()["data"]
            second = self.client.get(
                f"/api/internal/comments?limit=2&cursor={page['next_cursor']}", headers=AUTH
            ).get_json()["data"]
        self.assertEqual([x["id"] for x in by_platform["items"]], ["c1"])
        self.assertEqual([x["id"] for x in page["items"]], ["c3", "c2"])
        self.assertEqual([x["id"] for x in second["items"]], ["c1"])
        self.assertFalse(second["has_more"])

    def test_list_filters_status_category_period_and_query(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            data = self.client.get(
                "/api/internal/comments?status=pending&category=question&from=2023-11-14&to=2023-11-15&q=software",
                headers=AUTH,
            ).get_json()["data"]
        self.assertEqual([x["id"] for x in data["items"]], ["c1"])

    def test_detail_returns_item_or_404(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            found = self.client.get("/api/internal/comments/c2", headers=AUTH)
            missing = self.client.get("/api/internal/comments/nope", headers=AUTH)
        self.assertEqual(found.status_code, 200)
        self.assertEqual(found.get_json()["data"]["id"], "c2")
        self.assertEqual(missing.status_code, 404)

    def _action(self, item, action, body=None, dispatch=None):
        self.item = item

        def _fake_mutate(_url, mutator, _msg):
            result, _changed = mutator([self.item])
            return result

        with _no_kv(), \
             patch.object(internal_api, "_load_json", side_effect=lambda *_a: [self.item]), \
             patch.object(internal_api, "_mutate", side_effect=_fake_mutate), \
             patch("api.webhook._http_post", return_value=dispatch or MagicMock(status_code=204)) as m_post:
            resp = self.client.post(
                f"/api/internal/comments/{self.item['id']}/{action}", headers=AUTH, json=body or {}
            )
        return resp, m_post

    def test_draft_saves_text_and_is_idempotent(self):
        item = dict(self.items[0])
        resp1, _ = self._action(item, "draft", {"reply_text": "Uso FL Studio"})
        resp2, _ = self._action(self.item, "draft", {"reply_text": "Uso FL Studio"})
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(self.item["status"], "draft")
        self.assertEqual(self.item["reply_text"], "Uso FL Studio")
        self.assertEqual(self.item["audit_log"][-1]["action"], "draft")
        self.assertTrue(resp2.get_json()["data"]["already"])

    def test_draft_saves_tone_and_audits_it(self):
        resp, _ = self._action(dict(self.items[0]), "draft", {"reply_text": "Grazie!", "tone": "amichevole"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.item["tone"], "amichevole")
        self.assertEqual(resp.get_json()["data"]["tone"], "amichevole")
        self.assertIn("tone=amichevole", self.item["audit_log"][-1]["detail"])

    def test_draft_rejects_unknown_tone(self):
        resp, _ = self._action(dict(self.items[0]), "draft", {"reply_text": "x", "tone": "sarcastico"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("invalid_tone:sarcastico", resp.get_json()["error"])

    def test_draft_without_tone_keeps_saved_tone(self):
        self._action(dict(self.items[0], tone="ironico", status="draft", reply_text="vecchia"), "draft", {"reply_text": "nuova"})
        self.assertEqual(self.item["tone"], "ironico")
        self.assertEqual(self.item["reply_text"], "nuova")

    def test_draft_same_text_with_new_tone_is_a_new_change(self):
        resp, _ = self._action(dict(self.items[0], tone="auto", status="draft", reply_text="ciao"), "draft", {"reply_text": "ciao", "tone": "professionale"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()["data"]["already"])
        self.assertEqual(self.item["tone"], "professionale")

    def test_list_and_detail_expose_default_tone(self):
        with patch.object(internal_api, "_load_json", return_value=self.items):
            listed = self.client.get("/api/internal/comments", headers=AUTH).get_json()["data"]["items"]
            detail = self.client.get("/api/internal/comments/c1", headers=AUTH).get_json()["data"]
        self.assertEqual(listed[0]["tone"], "auto")
        self.assertEqual(detail["tone"], "auto")

    def test_draft_rejects_sent_comment(self):
        item = dict(self.items[0], status="sent")
        resp, _ = self._action(item, "draft", {"reply_text": "x"})
        self.assertEqual(resp.status_code, 409)

    def test_approve_dispatches_once_and_traces_event(self):
        item = dict(self.items[0])
        resp1, post1 = self._action(item, "approve")
        resp2, post2 = self._action(self.item, "approve")
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(self.item["status"], "approved")
        self.assertEqual(self.item["audit_log"][-1]["action"], "approve")
        self.assertEqual(post1.call_count, 1)
        self.assertEqual(post1.call_args.kwargs["json"], {"ref": "main", "inputs": {"reply_id": "c1"}})
        self.assertTrue(resp2.get_json()["data"]["already"])
        self.assertEqual(post2.call_count, 0)

    def test_approve_dispatch_failure_restores_state(self):
        item = dict(self.items[0])
        resp, _ = self._action(item, "approve", dispatch=MagicMock(status_code=500))
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(self.item["status"], "pending")
        self.assertEqual(self.item["audit_log"][-1]["action"], "approve_failed")

    def test_ignore_and_spam_are_idempotent(self):
        item = dict(self.items[0])
        r1, _ = self._action(item, "ignore")
        r2, _ = self._action(self.item, "ignore")
        self.assertEqual(self.item["status"], "discarded")
        self.assertTrue(r2.get_json()["data"]["already"])
        r3, _ = self._action(self.item, "spam")
        r4, _ = self._action(self.item, "spam")
        self.assertEqual(self.item["status"], "spam")
        self.assertTrue(r4.get_json()["data"]["already"])
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r3.status_code, 200)

    def test_ignore_rejects_sent_comment(self):
        resp, _ = self._action(dict(self.items[0], status="sent"), "ignore")
        self.assertEqual(resp.status_code, 409)
        self.assertIn("invalid_state:sent", resp.get_json()["error"])

    def test_ignore_reports_mutator_already_flag(self):
        item = dict(self.items[0])
        with _no_kv(), \
             patch.object(internal_api, "_load_json", side_effect=lambda *_a: [item]), \
             patch.object(internal_api, "_mutate", return_value=(item, True)):
            resp = self.client.post("/api/internal/comments/c1/ignore", headers=AUTH, json={})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["data"]["already"])

    def test_approve_after_dispatch_failure_can_redispatch(self):
        item = dict(self.items[0])
        first, _ = self._action(item, "approve", dispatch=MagicMock(status_code=500))
        self.assertEqual(first.status_code, 502)
        self.assertEqual(self.item["send_state"], "error")
        second, post = self._action(self.item, "approve")
        self.assertEqual(second.status_code, 200)
        post.assert_called_once()
        self.assertEqual(self.item["send_state"], "dispatched")

    def test_approved_with_send_error_can_be_redispatched(self):
        item = dict(self.items[0], status="approved", send_state="error")
        resp, post = self._action(item, "approve")
        self.assertEqual(resp.status_code, 200)
        post.assert_called_once()
        self.assertEqual(self.item["audit_log"][-1]["action"], "approve_retry")

    def test_approved_and_dispatched_is_noop(self):
        item = dict(self.items[0], status="approved", send_state="dispatched")
        resp, post = self._action(item, "approve")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["data"]["already"])
        post.assert_not_called()

    def test_fresh_sending_claim_is_pending_noop(self):
        item = dict(
            self.items[0],
            status="approved",
            send_state="sending",
            send_requested_at=datetime.now(timezone.utc).isoformat(),
        )
        resp, post = self._action(item, "approve")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertTrue(data["already"])
        self.assertTrue(data["pending"])
        post.assert_not_called()

    def test_stale_sending_claim_requires_manual_review(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        item = dict(self.items[0], status="approved", send_state="sending", send_requested_at=old)
        resp, post = self._action(item, "approve")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertTrue(data["already"])
        self.assertTrue(data["manual_review"])
        self.assertEqual(data["send_state"], "unknown_sent")
        post.assert_not_called()
        self.assertEqual(self.item["send_state"], "unknown_sent")

    def test_unknown_sent_is_not_resent_without_force(self):
        item = dict(self.items[0], status="approved", send_state="unknown_sent")
        resp, post = self._action(item, "approve")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["data"]["manual_review"])
        post.assert_not_called()

    def test_unknown_sent_can_be_resent_with_explicit_force(self):
        item = dict(self.items[0], status="approved", send_state="unknown_sent")
        resp, post = self._action(item, "approve", {"force_resend": True})
        self.assertEqual(resp.status_code, 200)
        post.assert_called_once()
        self.assertEqual(self.item["send_state"], "dispatched")

    def test_unknown_action_is_rejected(self):
        resp, _ = self._action(dict(self.items[0]), "publish")
        self.assertEqual(resp.status_code, 400)


class TestMusicTranslateDispatch(unittest.TestCase):
    def setUp(self):
        internal_api._CLAIMS.clear()
        self.client = wh.app.test_client()

    def _post(self):
        return self.client.post(
            "/api/internal/music/translate",
            headers=AUTH,
            json={"idea_id": "i1", "title": "Titolo", "prompt": "testo"},
        )

    def test_double_translate_dispatches_once(self):
        with _no_kv(), patch(
            "api.webhook.trigger_autonomous_translation_workflow", return_value=(True, "Channel A")
        ) as trigger:
            first = self._post()
            second = self._post()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.get_json()["data"]["already"])
        trigger.assert_called_once()

    def test_translate_failure_releases_claim_for_retry(self):
        with _no_kv(), patch(
            "api.webhook.trigger_autonomous_translation_workflow",
            side_effect=[(False, ""), (True, "Channel A")],
        ) as trigger:
            first = self._post()
            second = self._post()
        self.assertEqual(first.status_code, 502)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(trigger.call_count, 2)


if __name__ == "__main__":
    unittest.main()
