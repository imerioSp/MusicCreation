import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai_config
import buffer_spotify_relaunch as bsr
import free_ai_router
import prompt_registry


class TestPromptRegistryAndCoreFixes(unittest.TestCase):
    def test_compose_system_prompt_includes_global_rules_and_contract(self):
        prompt_registry.clear_registry_cache()
        text = prompt_registry.compose_system_prompt(
            "main.songwriting",
            variables={"market": "Italian", "channel_key": "channel_b"},
            include_learned=False,
            include_runtime_hints=False,
        )
        self.assertIn("Italian", text)
        self.assertIn("REGOLE GLOBALI OBBLIGATORIE", text)
        self.assertIn("CONTRATTO OUTPUT (strict_json)", text)

    def test_compose_system_prompt_injects_runtime_quality_hints(self):
        with tempfile.TemporaryDirectory() as td:
            qfile = Path(td) / "q.json"
            qfile.write_text(
                json.dumps(
                    {
                        "prompt_quality": {
                            "text|default|test-model": {
                                "runs": 4,
                                "avg_quality": 55.0,
                                "schema_failures": 2,
                                "low_quality_runs": 2,
                                "high_latency_runs": 0,
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch("ai_quality_tracker.QUALITY_HISTORY_FILE", str(qfile)):
                with mock.patch.dict("os.environ", {"AI_QUALITY_TRACKER_FORCE": "1"}):
                    text = prompt_registry.compose_system_prompt(
                        "yt_catalog_audit.optimize",
                        model_id="test-model",
                        include_learned=False,
                        include_runtime_hints=True,
                    )
        self.assertIn("ADATTAMENTO RUNTIME QUALITÀ", text)
        self.assertIn("JSON", text)

    def test_ai_config_blocks_media_fallback_to_text_model(self):
        fake_client = mock.MagicMock()
        fake_client.models.generate_content.side_effect = RuntimeError("404 NOT_FOUND models/lyria-3.5")
        with self.assertRaises(RuntimeError):
            ai_config._gemini_generate_with_fallback(
                fake_client,
                "lyria-3.5",
                "Generate track",
                task_kind="media_gemini",
            )
        self.assertEqual(fake_client.models.generate_content.call_count, 1)

    def test_free_router_bypasses_free_providers_when_google_search_tool_requested(self):
        called = []

        def _fake_gemini():
            called.append("gemini")
            return free_ai_router.UnifiedAIResponse("ok", model_used="gemini-3.8-flash"), "gemini-3.8-flash"

        with mock.patch.dict("os.environ", {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "fake"}):
            with mock.patch("free_ai_router._call_openai_compatible") as m_oa:
                resp, used = free_ai_router.generate_with_free_cascade(
                    _fake_gemini,
                    model="gemini-3.8-flash",
                    contents="cerca trend reali",
                    config={"tools": [{"google_search": {}}]},
                    prefer_free=True,
                )
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(called, ["gemini"])
        m_oa.assert_not_called()

    def test_buffer_relaunch_copies_include_tiktok(self):
        copies = bsr.build_relaunch_copies(
            {"title": "Test Track", "artist": "Channel B", "spotify_url": "https://open.spotify.com/album/abc"}
        )
        self.assertIn("instagram", copies)
        self.assertIn("tiktok", copies)
        self.assertIn("threads", copies)


if __name__ == "__main__":
    unittest.main()
