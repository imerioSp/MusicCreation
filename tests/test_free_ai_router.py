import json
import os
import unittest
from unittest.mock import MagicMock, patch

try:
    from pydantic import BaseModel

    class _DemoSchema(BaseModel):
        title: str
        score: int
except ImportError:
    class _DemoSchema:
        def __init__(self, title: str, score: int):
            self.title = title
            self.score = score

        @classmethod
        def model_json_schema(cls) -> dict:
            return {
                "type": "object",
                "properties": {"title": {"type": "string"}, "score": {"type": "integer"}},
                "required": ["title", "score"],
            }

        @classmethod
        def model_validate_json(cls, raw: str):
            data = json.loads(raw)
            return cls(title=str(data["title"]), score=int(data["score"]))


import free_ai_router as far
import opencode_reviewer as ocr
from usage_tracker import RunUsageTracker


class TestFreeAIRouterAndPRApprove(unittest.TestCase):
    def test_cascade_uses_openrouter_free_primary_with_pydantic_schema(self):
        gemini_called = False

        def fake_gemini():
            nonlocal gemini_called
            gemini_called = True
            return MagicMock(text="gemini"), "gemini-3.8-flash"

        or_reply = {
            "choices": [{"message": {"content": '```json\n{"title": "Phonk Hit", "score": 95}\n```'}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        }
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test", "OPENCODE_API_KEY": ""}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3.5-lightning:free"]):
                with patch("free_ai_router._http_post_json", return_value=or_reply) as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        fake_gemini,
                        model="gemini-3.8-flash",
                        contents="Genera titolo",
                        config={"response_schema": _DemoSchema},
                    )
        self.assertFalse(gemini_called)
        self.assertEqual(resp.provider, "openrouter_free")
        self.assertEqual(used, "openrouter/nvidia/nemotron-3.5-lightning:free")
        self.assertIsInstance(resp.parsed, _DemoSchema)
        self.assertEqual(resp.parsed.title, "Phonk Hit")
        self.assertEqual(resp.parsed.score, 95)
        self.assertIn("openrouter.ai/api/v1/chat/completions", mock_post.call_args.args[0])

    def test_cascade_falls_back_to_opencode_free_when_openrouter_fails(self):
        oc_reply = {
            "choices": [{"message": {"content": "<think>ragionamento</think>Risposta pulita da OpenCode Zen"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
        }

        def fake_post(url, **kwargs):
            if "openrouter.ai" in url:
                raise RuntimeError("HTTP 429 rate limited")
            return oc_reply

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test", "OPENCODE_API_KEY": "oc-test"}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["openrouter/free"]):
                with patch("free_ai_router.discover_opencode_free_models", return_value=["deepseek-v4.1-flash-free"]):
                    with patch("free_ai_router._http_post_json", side_effect=fake_post):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                            model="gemini-3.8-flash",
                            contents="Ciao",
                        )
        self.assertEqual(resp.provider, "opencode_free")
        self.assertEqual(used, "opencode/deepseek-v4.1-flash-free")
        self.assertEqual(resp.text, "Risposta pulita da OpenCode Zen")

    def test_cascade_falls_back_to_gemini_last_if_all_free_fail(self):
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test", "OPENCODE_API_KEY": "oc-test"}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["openrouter/free"]):
                with patch("free_ai_router.discover_opencode_free_models", return_value=["big-pickle"]):
                    with patch("free_ai_router._http_post_json", side_effect=RuntimeError("down")):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (MagicMock(text="ok-gemini"), "gemini-3.8-flash"),
                            model="gemini-3.8-flash",
                            contents="Test fallback",
                        )
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(resp.text, "ok-gemini")

    def test_song_audio_and_cover_image_go_directly_to_gemini(self):
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test"}):
            with patch("free_ai_router._http_post_json") as mock_http:
                resp, used = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="lyria-audio"), "lyria-3-pro-preview"),
                    model="lyria-3-pro-preview",
                    contents="Phonk track 145 BPM",
                    task_kind="song_audio",
                )
        mock_http.assert_not_called()
        self.assertEqual(used, "lyria-3-pro-preview")

    def test_usage_tracker_records_zero_cost_for_free_providers(self):
        ut = RunUsageTracker("test_script.py")
        free_resp = far.UnifiedAIResponse(
            "ok",
            provider="openrouter_free",
            model_used="openrouter/nvidia/nemotron-3.5-lightning:free",
            prompt_tokens=1000,
            completion_tokens=500,
        )
        ut.record_response("gemini-3.8-flash", free_resp)
        summary = ut.summary()
        self.assertEqual(summary["cost_usd"], 0.0)
        self.assertEqual(summary["cost_eur"], 0.0)
        self.assertIn("openrouter/nvidia/nemotron-3.5-lightning:free", summary["by_model"])

    @patch("opencode_reviewer._run_cmd")
    def test_approve_pull_request_handles_success_and_self_authored(self, mock_cmd):
        mock_cmd.return_value = MagicMock(returncode=0, stdout="Approved", stderr="")
        ok, msg = ocr.approve_pull_request("44", "Looks good")
        self.assertTrue(ok)
        self.assertEqual(mock_cmd.call_args.args[0][:4], ["gh", "pr", "review", "44"])
        self.assertIn("--approve", mock_cmd.call_args.args[0])

        mock_cmd.return_value = MagicMock(returncode=1, stdout="", stderr="Can not approve your own pull request")
        ok2, msg2 = ocr.approve_pull_request("44", "Self PR")
        self.assertTrue(ok2)
        self.assertIn("self-authored", msg2.lower())



    def test_provider_priority_opencode_for_code_review_and_openrouter_for_general(self):
        self.assertEqual(far.get_provider_priority("code_review"), ["opencode_free", "opencode_cheap", "openrouter_free"])
        self.assertEqual(far.get_provider_priority("pr_review"), ["opencode_free", "opencode_cheap", "openrouter_free"])
        self.assertEqual(far.get_provider_priority("text"), ["openrouter_free", "opencode_free", "opencode_cheap"])
        self.assertEqual(far.get_provider_priority("song_lyrics"), ["openrouter_free", "opencode_free", "opencode_cheap"])

    def test_code_review_task_uses_opencode_free_before_openrouter(self):
        oc_reply = {
            "choices": [{"message": {"content": "Review completata da OpenCode"}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 15, "total_tokens": 55},
        }
        called_urls = []

        def fake_post(url, **kwargs):
            called_urls.append(url)
            return oc_reply

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test", "OPENCODE_API_KEY": "oc-test"}):
            with patch("free_ai_router.discover_opencode_free_models", return_value=["deepseek-v4.1-flash-free"]):
                with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3.5-lightning:free"]):
                    with patch("free_ai_router._http_post_json", side_effect=fake_post):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                            model="gemini-3.8-flash",
                            contents="Controlla diff PR",
                            task_kind="code_review",
                        )
        self.assertEqual(resp.provider, "opencode_free")
        self.assertEqual(used, "opencode/deepseek-v4.1-flash-free")
        self.assertTrue(called_urls[0].startswith("https://opencode.ai/zen/v1/"))

    def test_runtime_health_demotes_recently_failed_free_model(self):
        far._RUNTIME_HEALTH.clear()
        far._MODEL_CATALOG_CACHE.clear()
        fake_catalog = [
            {"id": "nvidia/nemotron-3.5-lightning:free", "context_length": 256000},
            {"id": "google/gemma-4-26b-a4b-it:free", "context_length": 256000},
        ]
        far.record_runtime_health("openrouter_free", "nvidia/nemotron-3.5-lightning:free", ok=False, latency_s=2.0)
        far.record_runtime_health("openrouter_free", "google/gemma-4-26b-a4b-it:free", ok=True, latency_s=3.5)
        with patch("free_ai_router._fetch_openrouter_free_catalog", return_value=fake_catalog):
            picked = far.discover_openrouter_free_models(max_models=2, task_kind="text")
        self.assertEqual(picked[0], "google/gemma-4-26b-a4b-it:free")
        far._RUNTIME_HEALTH.clear()


    def test_image_generation_uses_openrouter_free_first_and_returns_gemini_inline_data(self):
        import base64
        fake_png = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 400)
        or_img_reply = {
            "data": [{"b64_json": base64.b64encode(fake_png).decode("ascii"), "media_type": "image/png"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 0, "total_tokens": 20},
        }
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test"}):
            with patch("free_ai_router.discover_openrouter_free_image_models", return_value=[{"id": "recraft/recraft-v4.1-flash-v2:free", "endpoint": "images"}]):
                with patch("free_ai_router._http_post_json", return_value=or_img_reply) as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                        model="gemini-3.1-flash-lite-image",
                        contents="Generate a 1:1 phonk album cover",
                        task_kind="image_gen",
                    )
        self.assertEqual(resp.provider, "openrouter_free")
        self.assertEqual(used, "openrouter/recraft/recraft-v4.1-flash-v2:free")
        self.assertIn("openrouter.ai/api/v1/images", mock_post.call_args.args[0])
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.data, fake_png)

        ut = RunUsageTracker("main.py")
        ut.record_response("gemini-3.1-flash-lite-image", resp, extra_kind="image")
        self.assertEqual(ut.summary()["cost_usd"], 0.0)

    def test_image_generation_falls_back_to_gemini_when_no_free_image_models_active(self):
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test"}):
            with patch("free_ai_router.discover_openrouter_free_image_models", return_value=[]):
                resp, used = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="gemini-cover"), "gemini-3.1-flash-lite-image"),
                    model="gemini-3.1-flash-lite-image",
                    contents="Album cover prompt",
                    task_kind="image_gen",
                )
        self.assertEqual(used, "gemini-3.1-flash-lite-image")
        self.assertEqual(resp.text, "gemini-cover")

    def test_image_generation_falls_back_to_gemini_on_openrouter_error(self):
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test"}):
            with patch("free_ai_router.discover_openrouter_free_image_models", return_value=[{"id": "demo/img:free", "endpoint": "images"}]):
                with patch("free_ai_router._http_post_json", side_effect=RuntimeError("HTTP 429")):
                    resp, used = far.generate_with_free_cascade(
                        lambda: (MagicMock(text="gemini-fallback-cover"), "gemini-3.1-flash-lite-image"),
                        model="gemini-3.1-flash-lite-image",
                        contents="Album cover prompt",
                        task_kind="image_gen",
                    )
        self.assertEqual(used, "gemini-3.1-flash-lite-image")
        self.assertEqual(resp.text, "gemini-fallback-cover")


class TestOpenCodeGoAndCheapFallback(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()
        far._RUNTIME_HEALTH.clear()

    def test_cascade_falls_back_to_opencode_go_with_session_header(self):
        seen_calls = []

        def fake_get_json(url, headers=None, timeout=8):
            if "openrouter.ai" in url:
                return {"data": [{"id": "qwen/qwen3-coder:free", "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"}}]}
            if "/zen/go/v1/models" in url:
                return {"data": [{"id": "minimax-m3"}, {"id": "glm-5.3-flash"}]}
            return {"data": [{"id": "deepseek-v4.1-flash-free"}]}

        def fake_post_json(url, headers=None, payload=None, timeout=75):
            seen_calls.append((url, dict(headers or {}), dict(payload or {})))
            if "/zen/go/v1/chat/completions" in url:
                return {"choices": [{"message": {"content": "ok-from-go"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            raise RuntimeError("HTTP 429 rate limited")

        with patch.dict(
            os.environ,
            {
                "FREE_AI_ROUTER_ENABLED": "1",
                "OPENROUTER_API_KEY": "or-test",
                "OPENCODE_API_KEY": "oc-go-test",
                "OPENCODE_USE_GO": "1",
                "OPENCODE_ALLOW_CHEAP_PAID": "1",
                "OPENCODE_SESSION_ID": "",
                "OPENCODE_USER_AGENT": "",
            },
            clear=False,
        ):
            with patch.object(far, "_http_get_json", side_effect=fake_get_json), \
                 patch.object(far, "_http_post_json", side_effect=fake_post_json):
                resp, used = far.generate_with_free_cascade(
                    lambda: (None, "gemini-should-not-run"),
                    contents="Scrivi ciao",
                    task_kind="text",
                )
        self.assertEqual(resp.text, "ok-from-go")
        self.assertEqual(used, "opencode/glm-5.3-flash")
        go_calls = [c for c in seen_calls if "/zen/go/v1/chat/completions" in c[0]]
        self.assertEqual(len(go_calls), 1)
        self.assertEqual(go_calls[0][2]["model"], "glm-5.3-flash")
        self.assertTrue(go_calls[0][1].get("x-opencode-session", "").startswith("musiccreation-"))
        self.assertEqual(go_calls[0][1].get("User-Agent"), "MusicCreation/1.0")

    def test_cascade_recovers_from_go_400_to_opencode_cheap_paid_before_gemini(self):
        seen_calls = []

        def fake_get_json(url, headers=None, timeout=8):
            if "openrouter.ai" in url:
                return {"data": [{"id": "qwen/qwen3-coder:free", "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"}}]}
            if "/zen/go/v1/models" in url:
                return {"data": [{"id": "glm-5.3-flash"}]}
            return {"data": [{"id": "deepseek-v4.1-flash-free"}]}

        def fake_post_json(url, headers=None, payload=None, timeout=75):
            seen_calls.append((url, dict(headers or {}), dict(payload or {})))
            if "/zen/go/v1/chat/completions" in url:
                raise RuntimeError("HTTP 400 MissingSessionID")
            if "/zen/v1/chat/completions" in url and payload.get("model") == "gpt-6-luna":
                return {"choices": [{"message": {"content": "ok-from-cheap"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            raise RuntimeError("HTTP 429 rate limited")

        with patch.dict(
            os.environ,
            {
                "FREE_AI_ROUTER_ENABLED": "1",
                "OPENROUTER_API_KEY": "or-test",
                "OPENCODE_API_KEY": "oc-go-test",
                "OPENCODE_USE_GO": "1",
                "OPENCODE_ALLOW_CHEAP_PAID": "1",
                "OPENCODE_SESSION_ID": "",
                "OPENCODE_USER_AGENT": "",
            },
            clear=False,
        ):
            with patch.object(far, "_http_get_json", side_effect=fake_get_json), \
                 patch.object(far, "_http_post_json", side_effect=fake_post_json):
                resp, used = far.generate_with_free_cascade(
                    lambda: (None, "gemini-should-not-run"),
                    contents="Scrivi ciao",
                    task_kind="text",
                )
        self.assertEqual(resp.text, "ok-from-cheap")
        self.assertEqual(used, "opencode-cheap/gpt-6-luna")
        cheap_calls = [c for c in seen_calls if "/zen/v1/chat/completions" in c[0] and c[2].get("model") == "gpt-6-luna"]
        self.assertEqual(len(cheap_calls), 1)
        self.assertNotIn("x-opencode-session", cheap_calls[0][1])

    def test_paid_fallbacks_disabled_by_env_goes_straight_to_gemini(self):
        seen_calls = []
        gemini_called = []

        def fake_get_json(url, headers=None, timeout=8):
            if "openrouter.ai" in url:
                return {"data": [{"id": "qwen/qwen3-coder:free", "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"}}]}
            if "/zen/go/v1/models" in url:
                return {"data": [{"id": "glm-5.3-flash"}]}
            return {"data": [{"id": "deepseek-v4.1-flash-free"}]}

        def fake_post_json(url, headers=None, payload=None, timeout=75):
            seen_calls.append((url, dict(payload or {})))
            raise RuntimeError("HTTP 429 rate limited")

        def fake_gemini():
            gemini_called.append(True)
            return MagicMock(text="gemini-final"), "gemini-3.8-flash"

        with patch.dict(
            os.environ,
            {
                "FREE_AI_ROUTER_ENABLED": "1",
                "OPENROUTER_API_KEY": "or-test",
                "OPENCODE_API_KEY": "oc-go-test",
                "OPENCODE_USE_GO": "0",
                "OPENCODE_ALLOW_CHEAP_PAID": "0",
            },
            clear=False,
        ):
            with patch.object(far, "_http_get_json", side_effect=fake_get_json), \
                 patch.object(far, "_http_post_json", side_effect=fake_post_json):
                resp, used = far.generate_with_free_cascade(
                    fake_gemini,
                    contents="Scrivi ciao",
                    task_kind="text",
                )
        self.assertTrue(gemini_called)
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(resp.text, "gemini-final")
        self.assertFalse(any("/zen/go/v1/chat/completions" in url for url, _ in seen_calls))
        self.assertFalse(any(p.get("model") in far.OPENCODE_CHEAP_PAID_MODELS for _, p in seen_calls))

    def test_is_go_openai_compatible_filters_non_chat_and_anthropic_models(self):
        self.assertTrue(far._is_go_openai_compatible("glm-5.3-flash"))
        self.assertTrue(far._is_go_openai_compatible("deepseek-v4.1-flash"))
        self.assertFalse(far._is_go_openai_compatible(""))
        self.assertFalse(far._is_go_openai_compatible("claude-haiku-5.5"))
        self.assertFalse(far._is_go_openai_compatible("minimax-m3"))
        self.assertFalse(far._is_go_openai_compatible("text-embedding-4"))
        self.assertFalse(far._is_go_openai_compatible("whisper-large"))

    def test_cheap_model_override_strips_provider_prefix(self):
        with patch.dict(os.environ, {"OPENCODE_CHEAP_MODEL": "opencode-cheap/deepseek-v4.1-flash"}, clear=False):
            picked = far.discover_opencode_cheap_paid_models(max_models=2)
        self.assertEqual(picked[0], "deepseek-v4.1-flash")
        self.assertEqual(len(picked), 3)

    def test_code_fallback_lists_stay_in_sync_with_router_catalog(self):
        self.assertEqual(
            ocr._get_opencode_go_code_fallback_models(),
            [f"opencode-go/{m}" for m in far.OPENCODE_GO_FALLBACK_MODELS if m != "deepseek-v4-pro"],
        )
        self.assertEqual(
            ocr._get_opencode_cheap_code_fallback_models(),
            [f"opencode/{m}" for m in far.OPENCODE_CHEAP_PAID_MODELS if m != "minimax-m3"],
        )
        with patch.object(far, "OPENCODE_GO_FALLBACK_MODELS", ["go-a", "deepseek-v4-pro"]), \
             patch.object(far, "OPENCODE_CHEAP_PAID_MODELS", ["cheap-a", "minimax-m3"]):
            self.assertEqual(ocr._get_opencode_go_code_fallback_models(), ["opencode-go/go-a"])
            self.assertEqual(ocr._get_opencode_cheap_code_fallback_models(), ["opencode/cheap-a"])

    def test_code_review_tracks_cheap_paid_model_as_paid_provider(self):
        with patch.object(ocr.ai_quality_tracker, "record_run") as mock_record:
            ocr.record_model_outcome(
                {}, "opencode/gpt-6-luna", ok=True, tests_ok=True, duration_s=12.0
            )
        self.assertEqual(mock_record.call_args.kwargs["provider"], "opencode_cheap")

    def test_code_review_tracks_go_model_as_paid_provider(self):
        with patch.object(ocr.ai_quality_tracker, "record_run") as mock_record:
            ocr.record_model_outcome(
                {}, "opencode-go/glm-5.3-flash", ok=True, tests_ok=True, duration_s=12.0
            )
        self.assertEqual(mock_record.call_args.kwargs["provider"], "opencode_go")

    def test_go_model_override_strips_provider_prefix(self):
        catalog = [{"id": "glm-5.3-flash", "context_length": 200_000}]
        with patch.dict(
            os.environ,
            {"OPENCODE_GO_MODEL": "opencode-go/deepseek-v4.1-flash"},
            clear=False,
        ), patch.object(far, "_fetch_opencode_go_catalog", return_value=catalog):
            picked = far.discover_opencode_go_models(max_models=2)
        self.assertEqual(picked, ["deepseek-v4.1-flash", "glm-5.3-flash"])

    def test_review_skips_paid_fallbacks_in_test_mode(self):
        with patch.dict(
            os.environ,
            {
                "TESTING": "1",
                "OPENCODE_API_KEY": "oc-go-test",
                "OPENCODE_ALLOW_PAID_FALLBACK_IN_TEST": "0",
            },
            clear=False,
        ), patch.object(ocr, "REPORT_FILE", "/tmp/opencode_review_report_missing.json"), \
             patch.object(ocr, "_run_cmd") as mock_cmd:
            mock_cmd.return_value = MagicMock(returncode=0, stdout="ok", stderr="")
            ok, used, _, _ = ocr.run_opencode_with_fallback(
                "prompt", ["opencode/deepseek-v4.1-flash-free"], "opencode"
            )
        self.assertTrue(ok)
        self.assertEqual(used, "opencode/deepseek-v4.1-flash-free")
        self.assertEqual(mock_cmd.call_count, 1)



class TestModelListsAndDiscoveryFilters(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()

    def tearDown(self):
        far._MODEL_CATALOG_CACHE.clear()

    def test_fallback_model_lists_match_verified_catalog(self):
        self.assertEqual(
            far.OPENROUTER_FALLBACK_MODELS,
            [
                "nvidia/nemotron-3.5-super-vl:free",
                "nvidia/nemotron-3.5-lightning:free",
                "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                "google/gemma-4-26b-a4b-it:free",
                "openrouter/free",
            ],
        )
        self.assertEqual(
            far.OPENCODE_ZEN_FALLBACK_MODELS,
            [
                "deepseek-v4.1-flash-free",
                "hy4-flash-free",
                "nemotron-3.5-super-vl-free",
                "mimo-v2.6-flash-free",
                "nemotron-3.5-lightning-free",
                "flint-v1.1-free",
                "big-pickle",
            ],
        )
        self.assertIn("hy4-flash", far.OPENCODE_GO_FALLBACK_MODELS)
        self.assertNotIn("kimi-k2.7-code", far.OPENCODE_GO_FALLBACK_MODELS)
        self.assertNotIn("claude-haiku-5.5", far.OPENCODE_CHEAP_PAID_MODELS)
        self.assertEqual(
            ocr.FALLBACK_FREE_MODELS,
            [
                "opencode/deepseek-v4.1-flash-free",
                "opencode/flint-v1.1-free",
                "opencode/hy4-flash-free",
                "opencode/nemotron-3.5-super-vl-free",
                "opencode/big-pickle",
            ],
        )

    def test_openrouter_discovery_excludes_toolcall_only_and_broken_models(self):
        zero = {"prompt": "0", "completion": "0"}
        payload = {
            "data": [
                {"id": "scaledown/toolcall:free", "context_length": 1_000_000, "pricing": zero},
                {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "context_length": 1_000_000, "pricing": zero},
                {"id": "nvidia/nemotron-3.5-super-vl:free", "context_length": 1_000_000, "pricing": zero},
                {"id": "nvidia/nemotron-3.5-lightning:free", "context_length": 1_000_000, "pricing": zero},
            ]
        }
        with patch("free_ai_router._http_get_json", return_value=payload):
            catalog = far._fetch_openrouter_free_catalog(force_refresh=True)
        ids = [item["id"] for item in catalog]
        self.assertNotIn("scaledown/toolcall:free", ids)
        self.assertNotIn("nvidia/nemotron-3-ultra-550b-a55b:free", ids)
        self.assertIn("nvidia/nemotron-3.5-super-vl:free", ids)
        self.assertIn("nvidia/nemotron-3.5-lightning:free", ids)
        self.assertTrue(far._is_unusable_openrouter_free_model("vendor/other-toolcall:free"))
        self.assertFalse(far._is_unusable_openrouter_free_model("nvidia/nemotron-3.5-super-vl:free"))

    def test_opencode_discovery_skips_non_chat_and_non_chat_completions(self):
        payload = {
            "data": [
                {"id": "jev-1.13-free", "type": "decision", "recommended_api": "systemone", "limit": {"context": 64000}},
                {"id": "muse-ember-1.1-free", "type": "chat", "recommended_api": "responses", "limit": {"context": 1048576}},
                {"id": "hy4-flash-free", "type": "chat", "recommended_api": "chat-completions", "limit": {"context": 1048576}},
                {"id": "nemotron-3.5-super-vl-free", "type": "chat", "recommended_api": "chat-completions", "limit": {"context": 1048576}},
                {"id": "deepseek-v4.1-flash-free", "type": "chat", "recommended_api": "chat-completions", "limit": {"context": 200000}},
                {"id": "legacy-free"},
            ]
        }
        with patch("free_ai_router._http_get_json", return_value=payload):
            catalog = far._fetch_opencode_free_catalog(force_refresh=True)
        by_id = {item["id"]: item for item in catalog}
        self.assertNotIn("jev-1.13-free", by_id)
        self.assertNotIn("muse-ember-1.1-free", by_id)
        self.assertIn("legacy-free", by_id)
        self.assertEqual(by_id["hy4-flash-free"]["context_length"], 1048576)
        self.assertEqual(by_id["nemotron-3.5-super-vl-free"]["context_length"], 1048576)
        self.assertEqual(by_id["deepseek-v4.1-flash-free"]["context_length"], 200000)

    def test_catalog_context_length_prefers_context_length_then_limit(self):
        self.assertEqual(far._catalog_context_length({"context_length": 32000, "limit": {"context": 999}}), 32000)
        self.assertEqual(far._catalog_context_length({"limit": {"context": 1048576}}), 1048576)
        self.assertEqual(far._catalog_context_length({}, default=200_000), 200_000)
        self.assertEqual(far._catalog_context_length({"limit": {"context": "bad"}}, default=200_000), 200_000)



if __name__ == "__main__":
    unittest.main()

