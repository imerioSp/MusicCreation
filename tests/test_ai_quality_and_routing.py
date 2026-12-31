import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import ai_quality_tracker as aqt
import free_ai_router as far
import opencode_reviewer as ocr
import prompt_adapter as pa
from scripts.merge_state_json import merge_ai_quality_history


class TestUnifiedRoutingMediaFreeAndQualityTracker(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()
        far._RUNTIME_HEALTH.clear()

    def test_code_review_cascade_opencode_then_openrouter_then_gemini(self):
        self.assertEqual(far.get_provider_priority("code_review"), ["opencode_free", "opencode_cheap", "openrouter_free"])
        self.assertEqual(far.get_provider_priority("code_optimization"), ["opencode_free", "opencode_cheap", "openrouter_free"])

        called = []

        def fake_post(url, **kwargs):
            called.append(url)
            raise RuntimeError("HTTP 503 unavailable")

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k", "OPENCODE_API_KEY": "oc-k"}):
            with patch("free_ai_router.discover_opencode_free_models", return_value=["deepseek-v4.1-flash-free"]):
                with patch("free_ai_router.discover_openrouter_free_models", return_value=["qwen/qwen3-coder:free"]):
                    with patch("free_ai_router._http_post_json", side_effect=fake_post):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (MagicMock(text="gemini-code-fallback"), "gemini-3.8-flash"),
                            model="gemini-3.8-flash",
                            contents="Ottimizza questo modulo",
                            task_kind="code_optimization",
                        )
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(resp.text, "gemini-code-fallback")
        self.assertTrue(called[0].startswith("https://opencode.ai/zen/v1/"))
        self.assertTrue(called[1].startswith("https://opencode.ai/zen/"))
        self.assertTrue(any(u.startswith("https://openrouter.ai/api/v1/") for u in called[2:]))

    def test_opencode_cli_falls_back_to_gemini_only_after_all_free_fail(self):
        import json
        import os
        import subprocess
        import urllib.request
        from unittest.mock import patch
        import opencode_reviewer as ocr

        cli_models = []

        def fake_run_cmd(cmd, timeout=60, env=None):
            if "-m" in cmd:
                cli_models.append(cmd[cmd.index("-m") + 1])
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="429 rate limited")

        class _FakeGeminiResp:
            def __init__(self, payload_obj):
                self._raw = json.dumps(payload_obj).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        gemini_urls = []

        def fake_urlopen(req, timeout=90):
            gemini_urls.append(req.full_url)
            report = {
                "summary_it": "Review completata via API diretta Gemini",
                "applied_fixes": [],
                "structure_findings": [],
                "tests_reviewed": "OK",
                "decision_proposals": [],
            }
            return _FakeGeminiResp(
                {"candidates": [{"content": {"parts": [{"text": json.dumps(report)}]}}]}
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = os.path.join(tmpdir, ".opencode_review_report.json")
            with patch.object(ocr, "REPORT_FILE", report_path), \
                 patch.dict(
                     os.environ,
                     {
                         "GOOGLE_API_KEY": "fake-google-key",
                         "OPENCODE_ALLOW_GEMINI_FALLBACK_IN_TEST": "1",
                         "OPENCODE_ALLOW_PAID_FALLBACK_IN_TEST": "0",
                     },
                     clear=False,
                 ), \
                 patch.object(ocr, "_run_cmd", side_effect=fake_run_cmd), \
                 patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
                ok, used, _out, _dur = ocr.run_opencode_with_fallback(
                    "Fai code review",
                    ["opencode/glm-5.3-flash-free", "openrouter/qwen/qwen3-coder:free"],
                    "opencode",
                    allow_gemini_fallback=True,
                )

            self.assertTrue(ok)
            self.assertEqual(
                cli_models,
                ["opencode/glm-5.3-flash-free", "openrouter/qwen/qwen3-coder:free"],
            )
            self.assertTrue(used.startswith("gemini-api/"))
            self.assertTrue(
                any("generativelanguage.googleapis.com/v1beta/models/" in u for u in gemini_urls)
            )
            self.assertTrue(
                any(
                    "generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent" in u
                    for u in gemini_urls
                )
            )
            self.assertTrue(os.path.exists(report_path))

    def test_text_logic_priority_openrouter_then_opencode_then_gemini(self):
        self.assertEqual(far.get_provider_priority("text"), ["openrouter_free", "opencode_free", "opencode_cheap"])
        called = []

        def fake_post(url, **kwargs):
            called.append(url)
            if "openrouter.ai" in url:
                raise RuntimeError("429")
            return {"choices": [{"message": {"content": "OK da OpenCode Zen"}}], "usage": {"total_tokens": 25}}

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k", "OPENCODE_API_KEY": "oc-k"}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3-ultra:free"]):
                with patch("free_ai_router.discover_opencode_free_models", return_value=["glm-5.3-flash-free"]):
                    with patch("free_ai_router._http_post_json", side_effect=fake_post):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                            model="gemini-3.8-flash",
                            contents="Analizza trend",
                            task_kind="text",
                        )
        self.assertEqual(used, "opencode/glm-5.3-flash-free")
        self.assertTrue(called[0].startswith("https://openrouter.ai/api/v1/"))
        self.assertTrue(called[1].startswith("https://opencode.ai/zen/v1/"))

    def test_image_generation_uses_quality_openrouter_free_or_falls_back_to_gemini(self):
        fake_jpeg = b"\xff\xd8\xff\xe0" + (b"\x10\x20\x30\x40" * 5000)
        b64_img = base64.b64encode(fake_jpeg).decode("ascii")
        or_img_resp = {
            "choices": [{"message": {"images": [{"image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}}]}}],
            "usage": {"total_tokens": 100},
        }
        fake_catalog = [
            {"id": "black-forest-labs/flux-2-klein:free", "context_length": 32000, "output_modalities": ["image", "text"]},
        ]

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k"}):
            with patch("free_ai_router._fetch_openrouter_free_catalog", return_value=fake_catalog):
                with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                    with patch("free_ai_router._http_post_json", return_value=or_img_resp):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                            model="gemini-3.1-flash-lite-image",
                            contents="Neon phonk cover art, no text",
                            task_kind="image_gen",
                        )
        self.assertEqual(used, "openrouter/black-forest-labs/flux-2-klein:free")
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.data, fake_jpeg)

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k"}):
            with patch("free_ai_router._fetch_openrouter_free_catalog", return_value=fake_catalog):
                with patch("free_ai_router._validate_image_quality", return_value=(False, 256, 256, ["low_resolution"])):
                    with patch("free_ai_router._http_post_json", return_value=or_img_resp):
                        resp2, used2 = far.generate_with_free_cascade(
                            lambda: (MagicMock(text="gemini-img"), "gemini-3.1-flash-lite-image"),
                            model="gemini-3.1-flash-lite-image",
                            contents="Neon phonk cover art",
                            task_kind="image_gen",
                        )
        self.assertEqual(used2, "gemini-3.1-flash-lite-image")

    def test_music_generation_skips_tts_only_models_and_falls_back_to_gemini(self):
        fake_catalog = [
            {"id": "openai/whisper-tts:free", "context_length": 32000, "output_modalities": ["audio"]},
            {"id": "nvidia/nemotron-3-ultra:free", "context_length": 256000, "output_modalities": ["text"]},
        ]
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k"}):
            with patch("free_ai_router._fetch_openrouter_free_catalog", return_value=fake_catalog):
                self.assertEqual(far.discover_openrouter_free_media_models("song_audio"), [])
                with patch("free_ai_router._http_post_json") as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        lambda: (MagicMock(text="lyria-track"), "lyria-3.5"),
                        model="lyria-3.5",
                        contents="Italian Phonk 145 BPM",
                        task_kind="song_audio",
                    )
        mock_post.assert_not_called()
        self.assertEqual(used, "lyria-3.5")

    def test_quality_tracker_improves_model_selection_and_prompt_tuning_over_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "ai_quality_history.json"
            for _ in range(3):
                aqt.record_run(
                    task_kind="text",
                    provider="openrouter_free",
                    model_id="bad/model-a:free",
                    prompt_profile="open_weights_general",
                    prompt_text="Genera JSON",
                    ok=False,
                    quality_score=15.0,
                    latency_s=40.0,
                    issues=["schema_invalid", "high_latency"],
                    history_file=hfile,
                )
                aqt.record_run(
                    task_kind="text",
                    provider="openrouter_free",
                    model_id="good/model-b:free",
                    prompt_profile="open_weights_general",
                    prompt_text="Genera JSON",
                    ok=True,
                    quality_score=96.0,
                    latency_s=4.0,
                    issues=[],
                    history_file=hfile,
                )

            adj_bad = aqt.get_model_quality_adjustment("openrouter_free", "bad/model-a:free", "text", history_file=hfile)
            adj_good = aqt.get_model_quality_adjustment("openrouter_free", "good/model-b:free", "text", history_file=hfile)
            self.assertLess(adj_bad, 0.0)
            self.assertGreater(adj_good, 0.0)

            hints = aqt.get_prompt_tuning_hints("bad/model-a:free", "text", "open_weights_general", history_file=hfile)
            self.assertTrue(hints["strict_json_boost"])
            self.assertEqual(hints["temperature_cap"], 0.1)
            self.assertEqual(hints["budget_scale"], 0.8)
            self.assertTrue(any("JSON" in d for d in hints["extra_directives"]))

            with patch("prompt_adapter.ai_quality_tracker.get_prompt_tuning_hints", return_value=hints):
                adapted = pa.adapt_api_prompt(
                    "bad/model-a:free",
                    system_instruction="Base",
                    user_content="Task JSON",
                    wants_json=True,
                    task_kind="text",
                    provider="openrouter_free",
                    temperature=0.7,
                )
            self.assertEqual(adapted["temperature"], 0.1)
            self.assertIn("ADATTAMENTO QUALITÀ STORICA", adapted["system_instruction"])

    def test_record_run_keeps_zero_quality_in_moving_average(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "ai_quality_history.json"
            aqt.record_run(
                task_kind="text",
                provider="openrouter_free",
                model_id="zero/model:free",
                ok=False,
                quality_score=0.0,
                history_file=hfile,
            )
            aqt.record_run(
                task_kind="text",
                provider="openrouter_free",
                model_id="zero/model:free",
                ok=True,
                quality_score=100.0,
                history_file=hfile,
            )
            data = aqt.load_quality_history(hfile)
            model_rec = data["model_quality"]["text|openrouter_free|zero/model:free"]
            prompt_rec = data["prompt_quality"]["text|default|zero/model:free"]
            self.assertEqual(model_rec["runs"], 2)
            self.assertEqual(model_rec["avg_quality"], 50.0)
            self.assertEqual(prompt_rec["avg_quality"], 50.0)
            self.assertLess(
                aqt.get_model_quality_adjustment("openrouter_free", "zero/model:free", "text", history_file=hfile),
                0.0,
            )

    def test_record_run_keeps_zero_latency_baseline_in_moving_average(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "ai_quality_history.json"
            aqt.record_run(
                task_kind="text",
                provider="openrouter_free",
                model_id="lat/model:free",
                history_file=hfile,
            )
            aqt.record_run(
                task_kind="text",
                provider="openrouter_free",
                model_id="lat/model:free",
                latency_s=10.0,
                history_file=hfile,
            )
            data = aqt.load_quality_history(hfile)
            rec = data["model_quality"]["text|openrouter_free|lat/model:free"]
            self.assertEqual(rec["runs"], 2)
            self.assertEqual(rec["avg_latency_s"], 5.0)

    def test_zero_cost_catalog_rejects_nonzero_and_unknown_prices(self):
        self.assertTrue(far._is_zero_cost_openrouter_item({"id": "v/m", "pricing": {"prompt": "0", "completion": "0"}}))
        self.assertFalse(far._is_zero_cost_openrouter_item({"id": "v/m", "pricing": {"prompt": "-1", "completion": "0"}}))
        self.assertFalse(far._is_zero_cost_openrouter_item({"id": "v/m", "pricing": {"prompt": "0.0002", "completion": "0"}}))
        self.assertFalse(far._is_zero_cost_openrouter_item({"id": "v/m", "pricing": {}}))

    def test_media_quality_failure_counts_single_runtime_error(self):
        fake_jpeg = b"\xff\xd8\xff\xe0" + (b"\x10" * 200)
        payload = {"data": [{"b64_json": base64.b64encode(fake_jpeg).decode("ascii")}]}
        with patch("free_ai_router._http_post_json", return_value=payload):
            with patch("free_ai_router._validate_image_quality", return_value=(False, 256, 256, ["low_resolution"])):
                with patch("ai_quality_tracker.record_run"):
                    with self.assertRaises(ValueError):
                        far._call_openrouter_media(
                            api_key="or-k",
                            model_id="demo/img:free",
                            media_kind="image_gen",
                            user_content="Cover art",
                            endpoint="images",
                        )
        rec = far._RUNTIME_HEALTH["openrouter_free:demo/img:free"]
        self.assertEqual(rec["err"], 1)
        self.assertEqual(rec["ok"], 0)

    def test_merge_ai_quality_history_merges_all_counters(self):
        rem = {
            "model_quality": {},
            "prompt_quality": {
                "text|open_weights_general|m:free": {
                    "runs": 5,
                    "avg_quality": 70.0,
                    "schema_failures": 1,
                    "low_quality_runs": 1,
                    "high_latency_runs": 0,
                    "trimmed_runs": 2,
                    "last_used_at": "2026-11-28T06:00:00+00:00",
                }
            },
            "recent_runs": [],
        }
        loc = {
            "model_quality": {},
            "prompt_quality": {
                "text|open_weights_general|m:free": {
                    "runs": 4,
                    "avg_quality": 90.0,
                    "schema_failures": 2,
                    "low_quality_runs": 3,
                    "high_latency_runs": 2,
                    "trimmed_runs": 1,
                    "last_used_at": "2026-11-28T07:00:00+00:00",
                }
            },
            "recent_runs": [],
        }
        merged = merge_ai_quality_history(rem, loc)
        rec = merged["prompt_quality"]["text|open_weights_general|m:free"]
        self.assertEqual(rec["runs"], 5)
        self.assertEqual(rec["avg_quality"], 90.0)
        self.assertEqual(rec["schema_failures"], 2)
        self.assertEqual(rec["low_quality_runs"], 3)
        self.assertEqual(rec["high_latency_runs"], 2)
        self.assertEqual(rec["trimmed_runs"], 2)

    def test_merge_ai_quality_history_combines_remote_and_local_without_loss(self):
        rem = {
            "updated_at": "2026-11-28T06:00:00+00:00",
            "model_quality": {"text|openrouter_free|m1:free": {"runs": 3, "ok_runs": 3, "avg_quality": 92.0, "last_used_at": "2026-11-28T06:00:00+00:00"}},
            "prompt_quality": {},
            "recent_runs": [{"timestamp": "2026-11-28T06:00:00+00:00", "model_id": "m1:free", "prompt_hash": "aaa"}],
        }
        loc = {
            "updated_at": "2026-11-28T06:10:00+00:00",
            "model_quality": {"image_gen|gemini|gemini-3.1-flash-lite-image": {"runs": 2, "ok_runs": 2, "avg_quality": 90.0, "last_used_at": "2026-11-28T06:10:00+00:00"}},
            "prompt_quality": {},
            "recent_runs": [{"timestamp": "2026-11-28T06:10:00+00:00", "model_id": "gemini-3.1-flash-lite-image", "prompt_hash": "bbb"}],
        }
        merged = merge_ai_quality_history(rem, loc)
        self.assertEqual(merged["updated_at"], "2026-11-28T06:10:00+00:00")
        self.assertIn("text|openrouter_free|m1:free", merged["model_quality"])
        self.assertIn("image_gen|gemini|gemini-3.1-flash-lite-image", merged["model_quality"])
        self.assertEqual(len(merged["recent_runs"]), 2)
    def test_quality_evaluators_flag_degraded_outputs(self):
        self.assertEqual(aqt.evaluate_text_quality("x", ok=False), (0.0, ["api_error"]))
        self.assertEqual(aqt.evaluate_text_quality("   "), (5.0, ["empty_output"]))

        score, issues = aqt.evaluate_text_quality("non JSON", wants_json=True, schema_valid=False, min_text_chars=200)
        self.assertLess(score, 50.0)
        self.assertIn("schema_invalid", issues)
        self.assertIn("too_short", issues)

        score, issues = aqt.evaluate_text_quality(
            "<think>hidden</think> As an AI language model, I cannot fulfill this request.", latency_s=50.0
        )
        self.assertLess(score, 50.0)
        self.assertIn("leaked_think_tags", issues)
        self.assertIn("refusal_boilerplate", issues)
        self.assertIn("high_latency", issues)

        score, issues = aqt.evaluate_text_quality('{"ok": true}', wants_json=True, schema_valid=True, latency_s=2.0)
        self.assertGreaterEqual(score, 90.0)
        self.assertEqual(issues, [])

    def test_media_and_code_review_evaluators_stay_in_dedicated_module(self):
        score, issues = aqt.evaluate_media_quality(
            media_kind="image_gen", ok=True, byte_size=2000, width=256, height=256, issues=["upstream"]
        )
        self.assertLess(score, 50.0)
        self.assertEqual(issues, ["upstream", "low_resolution", "tiny_image_payload"])

        score, issues = aqt.evaluate_media_quality(media_kind="song_audio", ok=True, byte_size=300_000, latency_s=5.0)
        self.assertGreaterEqual(score, 90.0)
        self.assertEqual(issues, [])

        self.assertEqual(aqt.evaluate_code_review_quality(ok=False, tests_ok=True), (0.0, ["opencode_failed"]))
        score, issues = aqt.evaluate_code_review_quality(ok=True, tests_ok=False, duration_s=300.0, had_error=True)
        self.assertLess(score, 20.0)
        self.assertEqual(issues, ["tests_failed", "error_note", "high_latency"])
        score, issues = aqt.evaluate_code_review_quality(ok=True, tests_ok=True, duration_s=10.0)
        self.assertGreaterEqual(score, 95.0)
        self.assertEqual(issues, [])

    def test_dedicated_quality_module_contract_remains_isolated(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("free_ai_router.py", "prompt_adapter.py", "opencode_reviewer.py"):
            self.assertIn("import ai_quality_tracker", (root / name).read_text(encoding="utf-8"))
        for name in ("usage_tracker.py", "prompt_adapter.py", "free_ai_router.py"):
            source = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("def evaluate_text_quality", source)
            self.assertNotIn("def evaluate_media_quality", source)


if __name__ == "__main__":
    unittest.main()
