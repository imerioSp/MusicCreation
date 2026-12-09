import base64
import json
import os
import unittest
from unittest.mock import MagicMock, patch

import free_ai_router as far
from usage_tracker import RunUsageTracker


class _SongMiniSchema:
    def __init__(self, title: str, bpm: int):
        self.title = title
        self.bpm = bpm

    @classmethod
    def model_json_schema(cls) -> dict:
        return {
            "type": "object",
            "properties": {"title": {"type": "string"}, "bpm": {"type": "integer"}},
            "required": ["title", "bpm"],
        }

    @classmethod
    def model_validate_json(cls, raw: str):
        data = json.loads(raw)
        return cls(title=str(data["title"]), bpm=int(data["bpm"]))


class TestMetaMuseEmberIntegration(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()
        far._RUNTIME_HEALTH.clear()
        far.clear_provider_circuits()

    def test_disabled_by_default_does_not_call_meta_muse(self):
        with patch.dict(os.environ, {"META_MUSE_ENABLED": "0", "META_MUSE_API_KEY": "meta-secret"}, clear=False):
            self.assertFalse(far.is_meta_muse_enabled())
            with patch("free_ai_router._http_post_json") as mock_post:
                resp, used = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="gemini-ok"), "gemini-3.8-flash"),
                    model="gemini-3.8-flash",
                    contents="Test disabilitato",
                    prefer_free=False,
                )
        mock_post.assert_not_called()
        self.assertEqual(used, "gemini-3.8-flash")

    def test_enabled_routes_text_and_structured_json_to_muse_ember_1_1_first(self):
        meta_reply = {
            "choices": [{"message": {"content": '{"title": "Notte Phonk", "bpm": 145}'}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250},
        }
        seen = []

        def fake_post(url, **kwargs):
            seen.append((url, kwargs["payload"], kwargs["headers"]))
            return meta_reply

        env = {
            "META_MUSE_ENABLED": "1",
            "META_MUSE_API_KEY": "meta-key-123",
            "META_MUSE_MODEL": "muse-ember-1.1",
            "FREE_AI_ROUTER_ENABLED": "1",
            "OPENROUTER_API_KEY": "or-key",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router._http_post_json", side_effect=fake_post):
                resp, used = far.generate_with_free_cascade(
                    lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                    model="gemini-3.8-flash",
                    contents="Scrivi un brano phonk",
                    config={"response_schema": _SongMiniSchema},
                    task_kind="song_lyrics",
                )

        self.assertEqual(used, "meta/muse-ember-1.1")
        self.assertEqual(resp.provider, "meta_muse")
        self.assertIsInstance(resp.parsed, _SongMiniSchema)
        self.assertEqual(resp.parsed.title, "Notte Phonk")
        self.assertEqual(resp.parsed.bpm, 145)
        self.assertEqual(seen[0][0], "https://api.meta.ai/v1/chat/completions")
        self.assertEqual(seen[0][1]["model"], "muse-ember-1.1")
        self.assertEqual(seen[0][1]["reasoning_effort"], "medium")
        self.assertEqual(seen[0][2]["Authorization"], "Bearer meta-key-123")

    def test_triage_uses_low_reasoning_effort_and_rejects_none_override(self):
        with patch.dict(os.environ, {"META_MUSE_REASONING_EFFORT": "none"}, clear=False):
            self.assertEqual(far.get_meta_muse_reasoning_effort("comments_triage"), "low")
            self.assertEqual(far.get_meta_muse_reasoning_effort("song_lyrics"), "medium")

    def test_music_and_default_image_and_google_search_bypass_muse_ember_1_1(self):
        env = {
            "META_MUSE_ENABLED": "1",
            "META_MUSE_IMAGE_ENABLED": "0",
            "META_MUSE_API_KEY": "meta-key-123",
            "FREE_AI_ROUTER_ENABLED": "1",
            "OPENROUTER_API_KEY": "",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router._http_post_json") as mock_post:
                # 1) Musica (Lyria) -> mai su Meta Muse
                _, used_music = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="lyria"), "lyria-3.5"),
                    model="lyria-3.5",
                    contents="Phonk 145 BPM",
                    task_kind="song_audio",
                    prefer_free=False,
                )
                # 2) Immagine con META_MUSE_IMAGE_ENABLED=0 -> mai su muse-ember-1.1
                _, used_img = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="gemini-img"), "gemini-3.1-flash-lite-image"),
                    model="gemini-3.1-flash-lite-image",
                    contents="Album cover neon",
                    task_kind="image_gen",
                    prefer_free=False,
                )
                # 3) Google Search nativo -> diretto su Gemini
                _, used_search = far.generate_with_free_cascade(
                    lambda: (MagicMock(text="search-res"), "gemini-3.8-flash"),
                    model="gemini-3.8-flash",
                    contents="Trend oggi",
                    config={"tools": [{"google_search": {}}]},
                    task_kind="ideas",
                )
        mock_post.assert_not_called()
        self.assertEqual(used_music, "lyria-3.5")
        self.assertEqual(used_img, "gemini-3.1-flash-lite-image")
        self.assertEqual(used_search, "gemini-3.8-flash")

    def test_optional_muse_image_1_0_generates_cover_when_enabled(self):
        fake_png = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 500)
        meta_img_reply = {
            "data": [{"b64_json": base64.b64encode(fake_png).decode("ascii")}],
        }
        env = {
            "META_MUSE_ENABLED": "1",
            "META_MUSE_IMAGE_ENABLED": "1",
            "META_MUSE_API_KEY": "meta-key-123",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router._validate_image_quality", return_value=(True, 1024, 1024, [])):
                with patch("free_ai_router._http_post_json", return_value=meta_img_reply) as mock_post:
                    resp, used = far.generate_with_free_cascade(
                        lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                        model="gemini-3.1-flash-lite-image",
                        contents="Phonk album cover",
                        task_kind="media_gemini",
                        prefer_free=False,
                    )
        self.assertEqual(used, "meta/muse-image-1.0")
        self.assertEqual(mock_post.call_args.args[0], "https://api.meta.ai/v1/images/generations")
        self.assertEqual(resp.candidates[0].content.parts[0].inline_data.data, fake_png)

    def test_meta_muse_error_falls_back_transparently_to_existing_cascade(self):
        or_reply = {
            "choices": [{"message": {"content": "Fallback OpenRouter OK"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

        def fake_post(url, **kwargs):
            if "api.meta.ai" in url:
                raise RuntimeError("HTTP 429 rate limited")
            return or_reply

        env = {
            "META_MUSE_ENABLED": "1",
            "META_MUSE_API_KEY": "meta-key-123",
            "FREE_AI_ROUTER_ENABLED": "1",
            "OPENROUTER_API_KEY": "or-key",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["openrouter/free"]):
                with patch("free_ai_router._http_post_json", side_effect=fake_post):
                    resp, used = far.generate_with_free_cascade(
                        lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                        model="gemini-3.8-flash",
                        contents="Ciao",
                    )
        self.assertEqual(used, "openrouter/free")
        self.assertEqual(resp.text, "Fallback OpenRouter OK")

    def test_usage_tracker_prices_muse_ember_1_1_accurately(self):
        ut = RunUsageTracker("test_meta.py")
        resp = far.UnifiedAIResponse(
            "ok",
            provider="meta_muse",
            model_used="meta/muse-ember-1.1",
            prompt_tokens=1_000_000,
            completion_tokens=1_000_000,
        )
        ut.record_response("gemini-3.8-flash", resp)
        self.assertAlmostEqual(ut.summary()["cost_usd"], 0.42, places=4)


if __name__ == "__main__":
    unittest.main()
