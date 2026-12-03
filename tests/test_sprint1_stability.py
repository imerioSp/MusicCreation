import base64
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

import ai_config
import notify_buffer as nb
from api.webhook_utils import _decode_github_contents_payload
from scripts.merge_state_json import (
    merge_curator_blacklist,
    merge_curators_history,
    merge_history,
    merge_pending_unsubscribes,
    merge_yt_audit_proposals,
)


class TestSprint1Stability(unittest.TestCase):
    def test_merge_history_preserves_higher_status_and_unions_video_ids(self):
        remote = [
            {"id": "100_1", "status": "approved", "title": "Track A", "youtube_video_ids": ["vid_1"]},
            {"id": "100_2", "status": "pending", "title": "Track B"},
        ]
        local = [
            {"id": "100_1", "status": "pending", "title": "Track A", "youtube_video_ids": ["vid_2"]},
            {"id": "100_3", "status": "pending", "title": "Track C"},
        ]
        merged = merge_history(remote, local)
        by_id = {x["id"]: x for x in merged}
        self.assertEqual(set(by_id.keys()), {"100_1", "100_2", "100_3"})
        self.assertEqual(by_id["100_1"]["status"], "approved")
        self.assertEqual(by_id["100_1"]["youtube_video_ids"], ["vid_1", "vid_2"])

    def test_merge_yt_audit_proposals_prefers_applied_over_approved_over_pending(self):
        remote = [
            {"id": "p1", "status": "approved_all", "video_id": "v1"},
            {"id": "p2", "status": "pending", "video_id": "v2"},
        ]
        local = [
            {"id": "p1", "status": "applied_all", "video_id": "v1", "applied_at": "2026-12-03T10:00:00Z"},
            {"id": "p2", "status": "ignored", "video_id": "v2"},
        ]
        merged = merge_yt_audit_proposals(remote, local)
        by_id = {x["id"]: x for x in merged}
        self.assertEqual(by_id["p1"]["status"], "applied_all")
        self.assertEqual(by_id["p2"]["status"], "ignored")

    def test_merge_curators_and_unsubscribes(self):
        c_out = merge_curators_history(
            [{"to_email": "A@test.com", "id": "c1", "reply_outcome": ""}],
            [{"to_email": "a@test.com", "id": "c1", "reply_outcome": "positive_added"}],
        )
        self.assertEqual(len(c_out), 1)
        self.assertEqual(c_out[0]["reply_outcome"], "positive_added")

        bl_out = merge_curator_blacklist(
            [{"email": "scam@test.com", "reason": "r1"}],
            [{"email": "SCAM@test.com", "reason": "r2"}],
        )
        self.assertEqual(len(bl_out), 1)

        u_out = merge_pending_unsubscribes(
            [{"id": "u1", "status": "pending"}],
            [{"id": "u1", "status": "unsubscribed"}],
        )
        self.assertEqual(u_out[0]["status"], "unsubscribed")

    def test_use_buffer_token_is_thread_safe_and_resets_on_exception(self):
        barrier = threading.Barrier(2)
        seen: dict[str, str] = {}

        def _worker(name: str, tok: str):
            with nb.use_buffer_token(tok):
                barrier.wait(timeout=3)
                seen[name] = nb.get_active_buffer_token()

        t1 = threading.Thread(target=_worker, args=("t1", "tok_alpha"))
        t2 = threading.Thread(target=_worker, args=("t2", "tok_beta"))
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)

        self.assertEqual(seen, {"t1": "tok_alpha", "t2": "tok_beta"})

        prev = nb.get_active_buffer_token()
        with self.assertRaises(RuntimeError):
            with nb.use_buffer_token("tok_temp"):
                self.assertEqual(nb.get_active_buffer_token(), "tok_temp")
                raise RuntimeError("boom")
        self.assertEqual(nb.get_active_buffer_token(), prev)

    def test_decode_github_contents_payload_non_recursive_blob_and_loop_guard(self):
        blob_resp = Mock()
        blob_resp.raise_for_status = Mock()
        blob_resp.json.return_value = {
            "encoding": "base64",
            "content": base64.b64encode(b'{"ok": true}').decode("ascii"),
        }
        http_get = Mock(return_value=blob_resp)
        raw = _decode_github_contents_payload(
            {"content": "", "git_url": "https://api.github.com/repos/o/r/git/blobs/sha1"},
            http_get=http_get,
            gh_headers=lambda: {"Authorization": "Bearer x"},
        )
        self.assertEqual(json.loads(raw), {"ok": True})
        self.assertEqual(http_get.call_count, 1)

        # Payload malformato con git_url ripetuto e senza content/download_url: deve alzare ValueError senza ricorsione
        loop_resp = Mock()
        loop_resp.raise_for_status = Mock()
        loop_resp.json.return_value = {"content": "", "git_url": "https://api.github.com/loop"}
        http_get_loop = Mock(return_value=loop_resp)
        with self.assertRaises(ValueError):
            _decode_github_contents_payload(
                {"content": "", "git_url": "https://api.github.com/loop"},
                http_get=http_get_loop,
                gh_headers=lambda: {},
            )
        self.assertEqual(http_get_loop.call_count, 1)

    def test_get_genai_client_returns_none_without_key(self):
        with patch.dict(os.environ, {"GOOGLE_API_KEY": ""}, clear=False):
            self.assertIsNone(ai_config.get_genai_client())


if __name__ == "__main__":
    unittest.main()
