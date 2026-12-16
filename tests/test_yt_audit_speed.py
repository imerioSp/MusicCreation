import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import yt_catalog_audit as yca


def _video(vid, channel="itphonk"):
    return {"channel": channel, "video_id": vid, "privacy_status": "public"}


def _prop(title="Titolo"):
    p = MagicMock()
    p.model_dump.return_value = {"new_title": title}
    p.suggest_new_thumbnail = False
    p.thumbnail_prompt = ""
    p.new_title = title
    p.thumbnail_title_text = ""
    p.thumbnail_hook = ""
    p.thumbnail_badge = ""
    return p


class TestYtAuditSpeed(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.cache_path = Path(self._tmpdir.name) / "yt_audit_catalog_cache.json"

    def _run_main(
        self,
        *,
        catalog,
        generate,
        hop=0,
        max_props=20,
        budget=9999,
        workers=3,
        push=None,
        saved=None,
        cards=None,
        handoff=None,
    ):
        saved = [] if saved is None else saved
        cards = [] if cards is None else cards
        handoff = MagicMock() if handoff is None else handoff
        push_mock = push if push is not None else MagicMock(return_value=False)
        meta_mock = MagicMock(return_value=None)
        monetization = MagicMock()
        monetization.risk = yca.RISK_OK
        monetization.to_dict.return_value = {}

        def _load_json(path, default=None):
            if str(path) == str(yca.PROPOSALS_FILE) or str(path) == str(yca.HISTORY_FILE):
                return []
            return {"version": 1, "guidelines": {}}

        def _fetch(_yt, ch):
            return [v for v in catalog if v["channel"] == ch]

        _missing = object()

        with ExitStack() as stack:
            def _p(name, value=_missing, **kwargs):
                if value is not _missing:
                    stack.enter_context(patch.object(yca, name, value))
                else:
                    stack.enter_context(patch.object(yca, name, **kwargs))

            _p("load_json", side_effect=_load_json)
            _p("cleanup_proposals_and_previews", return_value={})
            _p("get_youtube_service", return_value=MagicMock())
            _p("fetch_full_catalog", side_effect=_fetch)
            stack.enter_context(patch.object(yca.ytac, "enrich_catalog_with_analytics", return_value=(0, {})))
            _p("annotate_catalog_diagnostics", return_value={})
            _p("apply_analytics_diagnostics", return_value={})
            _p("evaluate_and_self_optimize", meta_mock)
            _p("get_recently_proposed_video_ids", return_value=set())
            _p("collect_channel_booked_datetimes", return_value={})
            _p("opportunity_score", return_value=10)
            _p("analyze_video_monetization", return_value=monetization)
            _p("generate_proposal_for_video", side_effect=generate)
            _p("_run_channel_meta_audit")
            _p("save_json")
            _p("save_proposal_incremental", side_effect=lambda rec, **kw: saved.append(rec))
            _p("_git_push_incremental", push_mock)
            _p("send_proposal_card", side_effect=cards.append)
            _p("tg_post")
            _p("_UT")
            _p("CATALOG_CACHE_FILE", self.cache_path)
            _p("AUDIT_BUDGET_SECONDS", budget)
            _p("AUDIT_MAX_PROPOSALS", max_props)
            stack.enter_context(patch.object(yca.workflow_handoff, "get_continuation_hop", return_value=hop))
            stack.enter_context(patch.object(yca.workflow_handoff, "get_max_continuation_hops", return_value=4))
            stack.enter_context(patch.object(yca.workflow_handoff, "write_github_handoff_outputs", handoff))
            stack.enter_context(patch.dict(os.environ, {
                "YT_AUDIT_WORKERS": str(workers),
                "YT_AUDIT_RETRY_BASE_DELAY_S": "0",
            }))
            yca.main()
        return {"saved": saved, "cards": cards, "push": push_mock, "meta": meta_mock, "handoff": handoff}

    def test_parallel_generation_runs_concurrently_and_saves_all(self):
        catalog = [_video("v1"), _video("v2", "spim"), _video("v3")]
        barrier = threading.Barrier(3, timeout=10)

        def _generate(v, *_args, **_kwargs):
            barrier.wait()
            return _prop(f"nuovo {v['video_id']}")

        out = self._run_main(catalog=catalog, generate=_generate, workers=3)
        self.assertEqual(len(out["saved"]), 3)
        self.assertEqual({r["video_id"] for r in out["saved"]}, {"v1", "v2", "v3"})
        self.assertEqual(len(out["cards"]), 3)

    def test_max_proposals_caps_submitted_work(self):
        catalog = [_video("v1"), _video("v2"), _video("v3")]
        generate = MagicMock(side_effect=lambda v, *a, **k: _prop(v["video_id"]))

        out = self._run_main(catalog=catalog, generate=generate, max_props=1, workers=3)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(len(out["saved"]), 1)

    def test_time_budget_stops_loop_and_requests_continuation(self):
        catalog = [_video("v1"), _video("v2"), _video("v3")]

        def _generate(v, *_args, **_kwargs):
            time.sleep(0.05)
            return _prop(v["video_id"])

        handoff = MagicMock()
        out = self._run_main(catalog=catalog, generate=_generate, budget=0.01, workers=1, handoff=handoff)
        self.assertEqual(len(out["saved"]), 1)
        kwargs = handoff.call_args.kwargs
        self.assertTrue(kwargs["needs_continue"])
        self.assertEqual(kwargs["next_hop"], 1)
        # Il catalogo resta disponibile per l'hop successivo.
        self.assertTrue(self.cache_path.is_file())
        self.assertTrue(json.loads(self.cache_path.read_text(encoding="utf-8"))["videos"])

    def test_timeout_does_not_lose_rest_of_queue(self):
        catalog = [_video("v1"), _video("v2")]
        calls = []

        def _generate(v, *_args, **_kwargs):
            calls.append(v["video_id"])
            if v["video_id"] == "v1":
                raise TimeoutError("Timeout dopo 90s")
            return _prop("secondo")

        out = self._run_main(catalog=catalog, generate=_generate, workers=1)
        self.assertEqual(calls, ["v1", "v2"])
        self.assertEqual([r["video_id"] for r in out["saved"]], ["v2"])

    def test_429_is_retried_with_backoff(self):
        catalog = [_video("v1")]
        generate = MagicMock(side_effect=[Exception("429 Too Many Requests"), _prop("ok")])

        out = self._run_main(catalog=catalog, generate=generate, workers=1)
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(len(out["saved"]), 1)

    def test_hop_reuses_cached_catalog_and_skips_meta_optimization(self):
        cached = [_video("v1")]
        self.cache_path.write_text(
            json.dumps({"saved_at": time.time(), "videos": cached}), encoding="utf-8"
        )
        fetch = MagicMock()
        with patch.object(yca, "fetch_full_catalog", fetch):
            out = self._run_main(
                catalog=cached,
                generate=MagicMock(return_value=_prop()),
                hop=1,
            )
        fetch.assert_not_called()
        out["meta"].assert_not_called()
        self.assertEqual(len(out["saved"]), 1)

    def test_first_hop_runs_meta_optimization(self):
        out = self._run_main(
            catalog=[_video("v1")],
            generate=MagicMock(return_value=_prop()),
            hop=0,
        )
        out["meta"].assert_called_once()

    def test_failed_incremental_push_is_not_fatal(self):
        catalog = [_video("v1"), _video("v2")]
        push = MagicMock(side_effect=RuntimeError("push timeout"))

        out = self._run_main(
            catalog=catalog,
            generate=MagicMock(return_value=_prop()),
            workers=2,
            push=push,
        )
        self.assertEqual(len(out["saved"]), 2)
        self.assertEqual(len(out["cards"]), 2)
        self.assertEqual(push.call_count, 2)

    def test_catalog_cache_requires_continuation_and_freshness(self):
        with patch.object(yca, "CATALOG_CACHE_FILE", self.cache_path):
            self.assertEqual(yca._load_catalog_cache(0), [])
            yca._save_catalog_cache([{"video_id": "v1"}])
            self.assertEqual(yca._load_catalog_cache(1), [{"video_id": "v1"}])
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            data["saved_at"] = time.time() - yca.CATALOG_CACHE_TTL_S - 10
            self.cache_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(yca._load_catalog_cache(1), [])

    def test_rate_limit_detection(self):
        self.assertTrue(yca._is_rate_limit_error(Exception("HTTP 429 Too Many Requests")))
        self.assertTrue(yca._is_rate_limit_error(Exception("RESOURCE_EXHAUSTED: quota")))
        err = Exception("boom")
        err.status_code = 429
        self.assertTrue(yca._is_rate_limit_error(err))
        self.assertFalse(yca._is_rate_limit_error(Exception("Timeout dopo 90s")))


if __name__ == "__main__":
    unittest.main()
