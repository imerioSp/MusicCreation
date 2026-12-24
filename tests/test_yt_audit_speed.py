import json
import os
import subprocess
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


def _video(vid, channel="channel_b"):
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
            fetch_mock = MagicMock(side_effect=_fetch)
            _p("fetch_full_catalog", fetch_mock)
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
        return {"saved": saved, "cards": cards, "push": push_mock, "meta": meta_mock, "handoff": handoff, "fetch": fetch_mock}

    def test_parallel_generation_runs_concurrently_and_saves_all(self):
        catalog = [_video("v1"), _video("v2", "channel_a"), _video("v3")]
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
        out = self._run_main(
            catalog=cached,
            generate=MagicMock(return_value=_prop()),
            hop=1,
        )
        # Asserisce sul mock interno (quello che il codice usa davvero), non su un patch esterno.
        out["fetch"].assert_not_called()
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
            yca._save_catalog_cache([_video("v1")])
            self.assertEqual(yca._load_catalog_cache(1), [_video("v1")])
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            data["saved_at"] = time.time() - yca.CATALOG_CACHE_TTL_S - 10
            self.cache_path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(yca._load_catalog_cache(1), [])

    def test_catalog_cache_excludes_private_and_analytics_fields(self):
        videos = [
            {
                **_video("pub"),
                "avg_view_pct": 42.0,
                "net_subscribers": 7,
                "bottleneck_diagnosis": "weak_packaging_ctr",
                "campo_iniettato": "x",
            },
            {**_video("priv", "channel_a"), "privacy_status": "private"},
            {**_video("unl"), "privacy_status": "unlisted"},
        ]
        with patch.object(yca, "CATALOG_CACHE_FILE", self.cache_path):
            yca._save_catalog_cache(videos)
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            self.assertEqual([v["video_id"] for v in data["videos"]], ["pub"])
            self.assertEqual(yca._load_catalog_cache(1), [_video("pub")])

    def test_catalog_cache_discards_invalid_items(self):
        payload = {
            "saved_at": time.time(),
            "videos": [
                _video("ok"),
                "non-un-dict",
                {"channel": "channel_b"},  # senza video_id
                {**_video("titolo-lungo"), "title": "x" * 500},
                {**_video("tags-rotte"), "tags": "non-una-lista"},
            ],
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        with patch.object(yca, "CATALOG_CACHE_FILE", self.cache_path):
            self.assertEqual([v["video_id"] for v in yca._load_catalog_cache(1)], ["ok"])

    def test_worker_count_is_capped_at_8(self):
        catalog = [_video(f"v{i}") for i in range(10)]
        lock = threading.Lock()
        active = {"now": 0, "max": 0}

        def _generate(v, *_args, **_kwargs):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.03)
            with lock:
                active["now"] -= 1
            return _prop(v["video_id"])

        self._run_main(catalog=catalog, generate=_generate, workers=100)
        self.assertLessEqual(active["max"], 8)
        self.assertGreaterEqual(active["max"], 3)

    def test_clamp_workers_bounds(self):
        self.assertEqual(yca._clamp_workers("100"), 8)
        self.assertEqual(yca._clamp_workers("0"), 1)
        self.assertEqual(yca._clamp_workers("abc"), 3)
        self.assertEqual(yca._clamp_workers("4"), 4)

    def test_retry_does_not_start_after_deadline(self):
        calls = []
        clock = {"t": 100.0}

        def _mono():
            return clock["t"]

        def _sleep(s):
            clock["t"] += s

        def _fn():
            calls.append(clock["t"])
            clock["t"] += 1.0
            raise Exception("429 Too Many Requests")

        with patch.object(yca.time, "monotonic", _mono), patch.object(yca.time, "sleep", _sleep):
            with self.assertRaises(Exception):
                yca._call_with_rate_limit_retry(_fn, deadline_mono=105.0, attempts=5, base_delay_s=2.0)
        # t=100 tentativo, sleep 2; t=103 tentativo, sleep 1; t=105 deadline: niente terzo tentativo.
        self.assertEqual(len(calls), 2)

    def test_retry_skips_when_deadline_already_expired(self):
        fn = MagicMock()
        with self.assertRaises(TimeoutError):
            yca._call_with_rate_limit_retry(fn, deadline_mono=time.monotonic() - 1)
        fn.assert_not_called()

    def test_slow_incremental_push_times_out_and_disables_push(self):
        state_file = Path(self._tmpdir.name) / "yt_audit_proposals.json"
        state_file.write_text("[]", encoding="utf-8")
        yca._PUSH_STATE["disabled"] = False
        self.addCleanup(lambda: yca._PUSH_STATE.__setitem__("disabled", False))
        with patch.dict(os.environ, {"TESTING": "", "YT_AUDIT_PUSH_EACH_PROPOSAL": "1"}), patch.object(
            yca.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd="git", timeout=8)
        ) as run_mock:
            self.assertFalse(yca._git_push_incremental([str(state_file)], "prima"))
            self.assertTrue(yca._PUSH_STATE["disabled"])
            calls_after_first = run_mock.call_count
            self.assertFalse(yca._git_push_incremental([str(state_file)], "seconda"))
            self.assertEqual(run_mock.call_count, calls_after_first)

    def test_inflight_proposals_are_discarded_when_budget_is_reached(self):
        catalog = [_video("v1"), _video("v2"), _video("v3")]
        release = threading.Event()

        def _generate(v, *_args, **_kwargs):
            if v["video_id"] == "v1":
                time.sleep(0.25)
                return _prop("primo")
            release.wait(timeout=10)
            return _prop(v["video_id"])

        handoff = MagicMock()
        try:
            out = self._run_main(catalog=catalog, generate=_generate, budget=0.2, workers=3, handoff=handoff)
        finally:
            release.set()
        self.assertEqual([r["video_id"] for r in out["saved"]], ["v1"])
        self.assertTrue(handoff.call_args.kwargs["needs_continue"])

    def test_rate_limit_detection(self):
        self.assertTrue(yca._is_rate_limit_error(Exception("HTTP 429 Too Many Requests")))
        self.assertTrue(yca._is_rate_limit_error(Exception("RESOURCE_EXHAUSTED: quota")))
        err = Exception("boom")
        err.status_code = 429
        self.assertTrue(yca._is_rate_limit_error(err))
        self.assertFalse(yca._is_rate_limit_error(Exception("Timeout dopo 90s")))


if __name__ == "__main__":
    unittest.main()
