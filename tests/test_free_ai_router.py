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
            return MagicMock(text="gemini"), "gemini-2.5-flash"

        or_reply = {
            "choices": [{"message": {"content": '```json\n{"title": "Phonk Hit", "score": 95}\n```'}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160},
        }
        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-test", "OPENCODE_API_KEY": ""}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3-ultra:free"]):
                with patch("free_ai_router._http_post_json", return_value=or_reply) as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        fake_gemini,
                        model="gemini-3.8-flash",
                        contents="Genera titolo",
                        config={"response_schema": _DemoSchema},
                    )
        self.assertFalse(gemini_called)
        self.assertEqual(resp.provider, "openrouter_free")
        self.assertEqual(used, "openrouter/nvidia/nemotron-3-ultra:free")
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
            model_used="openrouter/nvidia/nemotron-3-ultra:free",
            prompt_tokens=1000,
            completion_tokens=500,
        )
        ut.record_response("gemini-3.8-flash", free_resp)
        summary = ut.summary()
        self.assertEqual(summary["cost_usd"], 0.0)
        self.assertEqual(summary["cost_eur"], 0.0)
        self.assertIn("openrouter/nvidia/nemotron-3-ultra:free", summary["by_model"])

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
        self.assertEqual(far.get_provider_priority("code_review"), ["opencode_free", "openrouter_free"])
        self.assertEqual(far.get_provider_priority("pr_review"), ["opencode_free", "openrouter_free"])
        self.assertEqual(far.get_provider_priority("text"), ["openrouter_free", "opencode_free"])
        self.assertEqual(far.get_provider_priority("song_lyrics"), ["openrouter_free", "opencode_free"])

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
                with patch("free_ai_router.discover_openrouter_free_models", return_value=["nvidia/nemotron-3-ultra:free"]):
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
            {"id": "nvidia/nemotron-3-ultra:free", "context_length": 256000},
            {"id": "baidu/ernie-5.5-flash-preview:free", "context_length": 256000},
        ]
        far.record_runtime_health("openrouter_free", "nvidia/nemotron-3-ultra:free", ok=False, latency_s=2.0)
        far.record_runtime_health("openrouter_free", "baidu/ernie-5.5-flash-preview:free", ok=True, latency_s=3.5)
        with patch("free_ai_router._fetch_openrouter_free_catalog", return_value=fake_catalog):
            picked = far.discover_openrouter_free_models(max_models=2, task_kind="text")
        self.assertEqual(picked[0], "baidu/ernie-5.5-flash-preview:free")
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

if __name__ == "__main__":
    unittest.main()

class TestOpenCodeGoAndCheapFallback(unittest.TestCase):
    def test_cascade_falls_back_to_opencode_go_with_session_header_and_then_cheap_paid(self):
        import free_ai_router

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
            },
            clear=False,
        ):
            free_ai_router._MODEL_CATALOG_CACHE.clear()
            with patch.object(free_ai_router, "_http_get_json", side_effect=fake_get_json), \
                 patch.object(free_ai_router, "_http_post_json", side_effect=fake_post_json):
                resp, used = free_ai_router.generate_with_free_cascade(
                    lambda: (None, "gemini-should-not-run"),
                    contents="Scrivi ciao",
                    task_kind="text",
                )
        self.assertEqual(resp.text, "ok-from-go")
        go_calls = [c for c in seen_calls if "/zen/go/v1/chat/completions" in c[0]]
        self.assertEqual(len(go_calls), 1)
        self.assertEqual(go_calls[0][2]["model"], "glm-5.3-flash")
        self.assertTrue(go_calls[0][1].get("x-opencode-session", "").startswith("musiccreation-"))
        self.assertEqual(go_calls[0][1].get("User-Agent"), "MusicCreation/1.0")

    def test_cascade_recovers_from_go_400_to_opencode_cheap_paid_before_gemini(self):
        import free_ai_router

        def fake_get_json(url, headers=None, timeout=8):
            if "openrouter.ai" in url:
                return {"data": [{"id": "qwen/qwen3-coder:free", "context_length": 128000, "pricing": {"prompt": "0", "completion": "0"}}]}
            if "/zen/go/v1/models" in url:
                return {"data": [{"id": "glm-5.3-flash"}]}
            return {"data": [{"id": "deepseek-v4.1-flash-free"}]}

        def fake_post_json(url, headers=None, payload=None, timeout=75):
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
            },
            clear=False,
        ):
            free_ai_router._MODEL_CATALOG_CACHE.clear()
            with patch.object(free_ai_router, "_http_get_json", side_effect=fake_get_json), \
                 patch.object(free_ai_router, "_http_post_json", side_effect=fake_post_json):
                resp, used = free_ai_router.generate_with_free_cascade(
                    lambda: (None, "gemini-should-not-run"),
                    contents="Scrivi ciao",
                    task_kind="text",
                )
        self.assertEqual(resp.text, "ok-from-cheap")
