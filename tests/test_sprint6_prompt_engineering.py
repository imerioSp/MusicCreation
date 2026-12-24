import random
import tempfile
import unittest
from pathlib import Path

import ai_quality_tracker as aqt
import free_ai_router as far
from ai.fewshot import build_fewshot_block


class TestSprint6PromptEngineeringFreeFirst(unittest.TestCase):
    def setUp(self):
        far._MODEL_CATALOG_CACHE.clear()
        far._RUNTIME_HEALTH.clear()

    def test_consecutive_schema_failures_trigger_24h_ban_and_reset_on_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "ai_quality_history.json"
            # 1° errore schema -> non ancora bannato
            aqt.record_run(
                task_kind="triage",
                provider="openrouter_free",
                model_id="flaky/json:free",
                ok=False,
                quality_score=10.0,
                issues=["schema_invalid"],
                history_file=hfile,
            )
            self.assertFalse(aqt.is_model_schema_banned("openrouter_free", "flaky/json:free", "triage", history_file=hfile))

            # 2° errore schema consecutivo -> bannato per 24h
            aqt.record_run(
                task_kind="triage",
                provider="openrouter_free",
                model_id="flaky/json:free",
                ok=False,
                quality_score=10.0,
                issues=["schema_invalid"],
                history_file=hfile,
            )
            self.assertTrue(aqt.is_model_schema_banned("openrouter_free", "flaky/json:free", "triage", history_file=hfile))

            # Successo valido -> reset del ban
            aqt.record_run(
                task_kind="triage",
                provider="openrouter_free",
                model_id="flaky/json:free",
                ok=True,
                quality_score=92.0,
                issues=[],
                history_file=hfile,
            )
            self.assertFalse(aqt.is_model_schema_banned("openrouter_free", "flaky/json:free", "triage", history_file=hfile))

    def test_exploit_explore_85_15_ordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "ai_quality_history.json"
            for _ in range(3):
                aqt.record_run(
                    task_kind="song_lyrics",
                    provider="openrouter_free",
                    model_id="proven/champ:free",
                    ok=True,
                    quality_score=91.0,
                    history_file=hfile,
                )
            ranked = [(80.0, "new/explorer:free"), (75.0, "proven/champ:free")]

            # Roll >= 0.15 -> Exploitation (85%): vince proven/champ:free
            rng_exploit = type("R", (), {"random": lambda self: 0.50})()
            picked_exp = far._apply_exploit_explore_ordering(
                ranked,
                provider="openrouter_free",
                task_kind="song_lyrics",
                max_models=2,
                explore_prob=0.15,
                rng=rng_exploit,
                history_file=hfile,
            )
            self.assertEqual(picked_exp[0], "proven/champ:free")

            # Roll < 0.15 -> Exploration (15%): promuove new/explorer:free
            rng_explore = type("R", (), {"random": lambda self: 0.05})()
            picked_new = far._apply_exploit_explore_ordering(
                ranked,
                provider="openrouter_free",
                task_kind="song_lyrics",
                max_models=2,
                explore_prob=0.15,
                rng=rng_explore,
                history_file=hfile,
            )
            self.assertEqual(picked_new[0], "new/explorer:free")

    def test_task_tiering_favors_fast_models_for_triage_and_large_for_creative(self):
        sc_fast_triage = far._score_free_model("deepseek-v4.1-flash-free", provider="opencode_free", task_kind="triage")
        sc_ultra_triage = far._score_free_model("nvidia/nemotron-3-ultra:free", provider="openrouter_free", task_kind="triage")
        self.assertGreater(sc_fast_triage, sc_ultra_triage)

        sc_ultra_creative = far._score_free_model("nvidia/nemotron-3-ultra:free", provider="openrouter_free", task_kind="song_lyrics")
        sc_glm_creative = far._score_free_model("glm-5.3-flash-free", provider="opencode_free", task_kind="song_lyrics")
        self.assertGreater(sc_ultra_creative, sc_glm_creative)

    def test_build_fewshot_block_selects_2_top_and_1_anti_example(self):
        history = [
            {"title": "Enrico Papi Funk", "channel": "Channel B", "genre": "Brazilian Phonk", "bpm": 145, "quality_rating": "top", "yt_stats": {"score": 180}},
            {"title": "Tiki Taka Funk", "channel": "Channel B", "genre": "Brazilian Phonk", "bpm": 142, "yt_stats": {"score": 120}},
            {"title": "Third Track", "channel": "Channel B", "genre": "Drift Phonk", "yt_stats": {"score": 40}},
            {"title": "Weak Flat Beat", "channel": "Channel B", "genre": "Phonk", "quality_rating": "low"},
        ]
        block = build_fewshot_block(channel_key="channel_b", history_items=history)
        self.assertIn("Enrico Papi Funk", block)
        self.assertIn("Tiki Taka Funk", block)
        self.assertNotIn("Third Track", block)
        self.assertIn("Weak Flat Beat", block)
        self.assertIn("ANTI-ESEMPIO DA EVITARE", block)

    def test_prompt_evolution_clean_rule_list_caps_at_5_and_dedupes_semantically(self):
        try:
            import prompt_evolution as pe
        except ImportError:
            self.skipTest("google-genai non installato in locale")
        rules = [
            "Usa un hook vocale potente nei primi 3 secondi del brano",
            "Usa hook vocale potente nei primi 3 secondi del brano!",  # quasi identica -> dedup
            "Regola 2 concreta",
            "Regola 3 concreta",
            "Regola 4 concreta",
            "Regola 5 concreta",
            "Regola 6 in eccesso",
        ]
        cleaned = pe.clean_rule_list(rules)
        self.assertEqual(len(cleaned), 5)
        self.assertNotIn("Regola 6 in eccesso", cleaned)

    def test_yt_catalog_audit_uses_static_system_instruction_for_caching(self):
        src = Path("yt_catalog_audit.py").read_text(encoding="utf-8")
        self.assertIn("def _get_static_video_audit_system_prompt()", src)
        self.assertIn('task_kind="seo_audit"', src)


if __name__ == "__main__":
    unittest.main()
