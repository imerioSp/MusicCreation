import base64
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import core_utils as cu
import yt_catalog_apply as ycap
from api import extra_commands as ec


class TestInfraBlock4(unittest.TestCase):
    def test_atomic_write_and_load_json_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            payload = {"emoji": "🔥", "items": [1, 2, 3]}
            cu.atomic_write_json(target, payload)
            self.assertEqual(cu.load_json_safe(target, {}), payload)

            # Nessun file .tmp residuo nella directory
            leftovers = list(Path(tmp).glob("*.tmp"))
            self.assertEqual(leftovers, [])

            # File corrotto -> fallback sicuro al default
            target.write_text("{broken json", encoding="utf-8")
            self.assertEqual(cu.load_json_safe(target, ["fb"]), ["fb"])

    def test_normalize_language_code_shared_helper(self):
        self.assertEqual(cu.normalize_language_code("Italian"), "it")
        self.assertEqual(cu.normalize_language_code("Ceco"), "cs")
        self.assertEqual(cu.normalize_language_code("pt_br"), "pt-BR")
        self.assertEqual(cu.normalize_language_code("zh-hant"), "zh-Hant")
        self.assertEqual(cu.normalize_language_code("zh-Hant-TW"), "zh-Hant-TW")
        self.assertEqual(cu.normalize_language_code("cs"), "cs")
        self.assertEqual(cu.normalize_language_code("cz"), "cs")
        self.assertEqual(cu.normalize_language_code("deu"), "de")
        self.assertEqual(cu.normalize_language_code("ces"), "cs")
        self.assertEqual(cu.normalize_language_code("ron"), "ro")
        self.assertEqual(cu.normalize_language_code("sqi"), "sq")
        self.assertEqual(cu.normalize_language_code("ell"), "el")
        self.assertEqual(cu.normalize_language_code("por"), "pt")
        self.assertIsNone(cu.normalize_language_code("none"))
        self.assertIsNone(cu.normalize_language_code("invalid language string"))
        self.assertEqual(cu.normalize_language_code("unknown", default="it"), "it")
        self.assertEqual(cu.normalize_base_language("pt-BR"), "pt")
        self.assertEqual(cu.normalize_base_language("Italian"), "it")
        self.assertEqual(cu.normalize_base_language("Czech"), "cs")
        self.assertEqual(cu.normalize_base_language("deu"), "de")
        self.assertEqual(cu.normalize_base_language("por"), "pt")
        self.assertIsNone(cu.normalize_base_language("auto"))

    def test_clip_text_shared_helper_handles_edge_limits(self):
        self.assertEqual(cu.clip_text("  ciao\n mondo  ", 40), "ciao mondo")
        self.assertEqual(cu.clip_text("abcdef", 6), "abcdef")
        self.assertEqual(cu.clip_text("abcdef", 5), "abcd…")
        self.assertEqual(cu.clip_text("abcdef", 2), "a…")
        self.assertEqual(cu.clip_text("abcdef", 1), "…")
        self.assertEqual(cu.clip_text("abcdef", 0), "")
        self.assertEqual(cu.clip_text("abcdef", -3), "")
        self.assertEqual(cu.clip_text(None, 10), "")
        self.assertIs(ec.clip_text, cu.clip_text)
        self.assertEqual(ec._short_txt("abcdef", 0), "")
        self.assertEqual(ec._short_txt("  a   b  ", 10), "a b")

    def test_youtube_quota_guard_estimates_and_caps_budget(self):
        g = cu.YouTubeQuotaGuard(max_units=500)
        prop_srt = {
            "id": "p1",
            "preview_thumb_path": "thumb.jpg",
            "drive_context": {"missing_srt": [{"file_name": "a.srt", "language": "it"}]},
        }
        est = g.estimate_proposal_cost(prop_srt, "all")
        self.assertGreaterEqual(est, 500)  # 1 + 50 + 400 + 50 = 501
        self.assertFalse(g.can_afford(est))

        prop_meta = {"id": "p2"}
        est_meta = g.estimate_proposal_cost(prop_meta, "meta")
        self.assertEqual(est_meta, 51)
        self.assertTrue(g.can_afford(est_meta))
        g.consume(est_meta, label="v2")
        self.assertEqual(g.remaining(), 449)

    def test_gh_read_json_many_runs_truly_in_parallel_and_preserves_order(self):
        ec.clear_read_cache()

        # Ogni chiamata resta in volo finché non sono partite tutte: se le
        # richieste fossero sequenziali il contatore non supererebbe 1. La
        # barriera è deterministica (nessuna attesa arbitraria di 5s): il
        # timeout scatta solo se il codice è davvero sequenziale, non se la CI
        # è lenta.
        specs = [(f"f{i}.json", {}) for i in range(6)]
        lock = threading.Lock()
        in_flight = 0
        max_in_flight = 0
        all_started = threading.Barrier(len(specs), timeout=30)

        def slow_get(url, headers=None, timeout=8):
            nonlocal in_flight, max_in_flight
            with lock:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            try:
                all_started.wait()
            except threading.BrokenBarrierError:
                self.fail("Le chiamate non sono partite in parallelo entro 30s")
            with lock:
                in_flight -= 1
            fname = url.rsplit("/", 1)[-1]
            encoded = base64.b64encode(json.dumps({"file": fname}).encode("utf-8")).decode("utf-8")
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {"content": encoded}
            return resp

        with patch.object(ec._HTTP_SESSION, "get", side_effect=slow_get):
            out = ec._gh_read_json_many("example-owner", "MusicCreation", specs, {"Authorization": "Bearer x"}, max_workers=6)

        self.assertEqual([x["file"] for x in out], [f"f{i}.json" for i in range(6)])
        self.assertEqual(max_in_flight, len(specs), "Le chiamate non sono partite tutte in parallelo")

    @patch("yt_catalog_apply.tg_post_safe")
    @patch("yt_catalog_apply.apply_single")
    def test_yt_catalog_apply_stops_gracefully_on_quota_budget(self, mock_apply, mock_tg):
        mock_apply.return_value = ["SEO+Config"]
        with tempfile.TemporaryDirectory() as tmp:
            prop_p = Path(tmp) / "props.json"
            hist_p = Path(tmp) / "hist.json"
            proposals = [
                {"id": "b1_v1", "batch_id": "b1", "channel": "channel_b", "video_id": "v1", "status": "approved_batch_meta", "current": {"views": 10, "views_per_day": 1.0}, "proposed": {}},
                {"id": "b1_v2", "batch_id": "b1", "channel": "channel_b", "video_id": "v2", "status": "approved_batch_meta", "current": {"views": 20, "views_per_day": 2.0}, "proposed": {}},
                {"id": "b1_v3", "batch_id": "b1", "channel": "channel_b", "video_id": "v3", "status": "approved_batch_meta", "current": {"views": 30, "views_per_day": 3.0}, "proposed": {}},
            ]
            prop_p.write_text(json.dumps(proposals), encoding="utf-8")
            hist_p.write_text("[]", encoding="utf-8")

            with patch.object(ycap, "PROPOSALS_FILE", str(prop_p)), \
                 patch.object(ycap, "HISTORY_FILE", str(hist_p)), \
                 patch.object(ycap, "APPLY_MODE", "batch_meta"), \
                 patch.object(ycap, "TARGET_ID", "b1"), \
                 patch.dict(os.environ, {"YT_DAILY_QUOTA_BUDGET": "110"}):
                ycap.main()

            saved = json.loads(prop_p.read_text(encoding="utf-8"))
            self.assertEqual(mock_apply.call_count, 2)
            self.assertEqual(saved[0]["status"], "applied_meta")
            self.assertEqual(saved[1]["status"], "applied_meta")
            self.assertEqual(saved[2]["status"], "approved_batch_meta")
            tg_text = mock_tg.call_args.kwargs["payload"]["text"]
            self.assertIn("Quota YouTube API", tg_text)

    def test_all_github_workflows_have_concurrency_configured(self):
        wf_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        wfs = list(wf_dir.glob("*.yml"))
        self.assertGreater(len(wfs), 0)
        for wf in wfs:
            content = wf.read_text(encoding="utf-8")
            with self.subTest(workflow=wf.name):
                self.assertIn("concurrency:", content, f"Manca concurrency: in {wf.name}")
                self.assertEqual(
                    content.count("concurrency:"), 1,
                    f"Blocco concurrency duplicato in {wf.name}",
                )
                self.assertIn("group:", content, f"Manca concurrency.group in {wf.name}")
                self.assertIn(
                    "cancel-in-progress:", content,
                    f"Manca concurrency.cancel-in-progress in {wf.name}",
                )


if __name__ == "__main__":
    unittest.main()
