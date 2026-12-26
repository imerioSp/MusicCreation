import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import free_ai_router as far
import opencode_reviewer as ocr
import prompt_adapter as pa

try:
    import ai_config
except ImportError:
    ai_config = None


class TestRuntimePromptAdapter(unittest.TestCase):
    def test_detect_model_profile_covers_all_families(self):
        self.assertEqual(pa.detect_model_profile("opencode/deepseek-v4.1-flash-free")["name"], "deepseek_glm_flash")
        self.assertEqual(pa.detect_model_profile("opencode/glm-5.3-flash-free")["name"], "deepseek_glm_flash")
        self.assertEqual(pa.detect_model_profile("openrouter/qwen/qwen3-coder:free")["name"], "coder_specialist")
        self.assertEqual(pa.detect_model_profile("openrouter/deepseek/deepseek-r1:free")["name"], "reasoning_think")
        self.assertEqual(pa.detect_model_profile("opencode/big-pickle")["name"], "compact_stealth")
        self.assertEqual(pa.detect_model_profile("opencode/flint-v1.1-free")["name"], "compact_stealth")
        self.assertEqual(pa.detect_model_profile("nvidia/nemotron-3.5-super-vl:free")["name"], "open_weights_general")
        self.assertEqual(pa.detect_model_profile("gemini-3.8-flash", provider="gemini")["name"], "gemini_native")
        self.assertEqual(pa.detect_model_profile("lyria-3-pro-preview", task_kind="song_audio")["name"], "gemini_media")

    def test_reasoning_model_strips_cot_nudge_and_caps_json_temperature(self):
        adapted = pa.adapt_api_prompt(
            "deepseek/deepseek-r1:free",
            system_instruction="Ragiona passo dopo passo prima di rispondere.\nAnalizza il brano.",
            user_content="Think step by step.\nRestituisci il punteggio.",
            wants_json=True,
            provider="openrouter_free",
            temperature=0.8,
        )
        self.assertEqual(adapted["profile"], "reasoning_think")
        self.assertNotIn("passo dopo passo", adapted["system_instruction"].lower())
        self.assertNotIn("think step by step", adapted["user_content"].lower())
        self.assertIn("VINCOLO FORMATO", adapted["system_instruction"])
        self.assertEqual(adapted["temperature"], 0.2)

    def test_media_prompt_is_never_altered(self):
        orig = "Brazilian Phonk 145 BPM, distorted cowbell, Italian meme hook"
        adapted = pa.adapt_api_prompt(
            "lyria-3-pro-preview",
            system_instruction="",
            user_content=orig,
            task_kind="song_audio",
            provider="gemini",
        )
        self.assertEqual(adapted["profile"], "gemini_media")
        self.assertEqual(adapted["user_content"], orig)
        self.assertEqual(adapted["system_instruction"], "")

    def test_fit_text_to_budget_preserves_head_and_tail_constraints(self):
        long_prompt = "INTRO_HEADER " + ("X" * 10000) + " FINAL_JSON_SCHEMA_RULE"
        fitted, trimmed = pa.fit_text_to_budget(long_prompt, 2000)
        self.assertTrue(trimmed)
        self.assertTrue(fitted.startswith("INTRO_HEADER"))
        self.assertTrue(fitted.endswith("FINAL_JSON_SCHEMA_RULE"))
        self.assertLessEqual(len(fitted), 2200)

    def test_fit_text_to_budget_never_exceeds_small_budget(self):
        long_prompt = "HEAD " + ("X" * 5000) + " TAIL"
        for budget in (1, 2, 50, 200, 500, 1000):
            fitted, trimmed = pa.fit_text_to_budget(long_prompt, budget)
            self.assertTrue(trimmed)
            self.assertLessEqual(len(fitted), budget, f"budget {budget} superato: {len(fitted)} char")

    def test_free_ai_router_adapts_prompt_differently_across_provider_fallback(self):
        seen_payloads = []

        def fake_post(url, **kwargs):
            seen_payloads.append((url, kwargs["payload"]))
            if "openrouter.ai" in url:
                raise RuntimeError("HTTP 429 rate limited")
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
            }

        with patch.dict(os.environ, {"FREE_AI_ROUTER_ENABLED": "1", "OPENROUTER_API_KEY": "or-k", "OPENCODE_API_KEY": "oc-k"}):
            with patch("free_ai_router.discover_openrouter_free_models", return_value=["deepseek/deepseek-r1:free"]):
                with patch("free_ai_router.discover_opencode_free_models", return_value=["big-pickle"]):
                    with patch("free_ai_router._http_post_json", side_effect=fake_post):
                        resp, used = far.generate_with_free_cascade(
                            lambda: (_ for _ in ()).throw(AssertionError("Gemini non doveva essere chiamato")),
                            model="gemini-3.8-flash",
                            contents="Analizza dati",
                            config={"response_mime_type": "application/json", "temperature": 0.9},
                        )
        self.assertEqual(used, "opencode/big-pickle")
        self.assertEqual(len(seen_payloads), 2)
        sys_or = seen_payloads[0][1]["messages"][0]["content"]
        sys_oc = seen_payloads[1][1]["messages"][0]["content"]
        self.assertIn("reasoning", sys_or.lower())
        self.assertIn("compatto", sys_oc.lower())
        self.assertLessEqual(seen_payloads[1][1]["temperature"], 0.2)

    @patch("opencode_reviewer._run_cmd")
    def test_opencode_runner_adapts_prompt_for_each_fallback_model(self, mock_cmd):
        mock_cmd.side_effect = [
            MagicMock(returncode=1, stdout="", stderr="500 error"),
            MagicMock(returncode=0, stdout='{"summary_it":"ok"}', stderr=""),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(ocr, "REPORT_FILE", str(Path(tmp) / ".opencode_review_report.json")):
                ok, used, _, _ = ocr.run_opencode_with_fallback(
                    "Esegui review PR",
                    ["opencode/deepseek-v4.1-flash-free", "opencode/big-pickle"],
                    "opencode",
                    effective_mode="pr",
                )
        self.assertTrue(ok)
        self.assertEqual(used, "opencode/big-pickle")
        prompt_1 = mock_cmd.call_args_list[0].args[0][-1]
        prompt_2 = mock_cmd.call_args_list[1].args[0][-1]
        self.assertIn("profilo=deepseek_glm_flash", prompt_1)
        self.assertIn("profilo=compact_stealth", prompt_2)
        self.assertIn("3-4 file", prompt_2)

    def test_gemini_fallback_readapts_prompt_when_enabled(self):
        if ai_config is None:
            self.skipTest("google-genai non installato in locale")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            RuntimeError("404 NOT_FOUND: model not found"),
            MagicMock(text="ok"),
        ]
        with patch.dict(os.environ, {"PROMPT_ADAPTATION_ENABLED": "1"}):
            resp, used = ai_config._gemini_generate_with_fallback(
                mock_client,
                "gemini-3.5-flash-lite",
                "Ciao",
                config={"system_instruction": "Base"},
                fallback_model="gemini-3.8-flash",
            )
        self.assertEqual(used, "gemini-3.8-flash")
        self.assertEqual(resp.text, "ok")
        cfg_used = mock_client.models.generate_content.call_args_list[1].kwargs["config"]
        self.assertIn("Gemini", cfg_used["system_instruction"])


if __name__ == "__main__":
    unittest.main()
