import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import prompt_evolution as pe


class TestPromptEvolution(unittest.TestCase):
    def test_clean_rule_list_strips_parentheses_and_caps_length(self):
        rules = [
            "Usa hook forte nei primi 90 caratteri (regia: voce energica)   ",
            "usa hook forte nei primi 90 caratteri",
            "R" * 220,
        ]
        cleaned = pe.clean_rule_list(rules, max_items=5, max_len=120)
        self.assertEqual(len(cleaned), 2)
        self.assertNotIn("(regia:", cleaned[0])
        self.assertLessEqual(len(cleaned[1]), 120)

    def test_rollback_triggers_when_current_version_underperforms(self):
        cfg = {
            "version": 3,
            "guidelines": {"channel_b": ["regola nuova debole"]},
            "previous_snapshot": {
                "version": 2,
                "guidelines": {"channel_b": ["regola precedente vincente"]},
            },
        }
        scores = {2: [20.0, 25.0, 18.0], 3: [-15.0, -10.0, -12.0]}
        msg = pe.check_and_apply_rollback(cfg, scores, drop_threshold=10.0)
        self.assertIsNotNone(msg)
        self.assertEqual(cfg["version"], 4)
        self.assertEqual(cfg["guidelines"]["channel_b"], ["regola precedente vincente"])

    def test_evolve_prompt_file_updates_version_and_preserves_nested_keys(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                Path("history.json").write_text(
                    json.dumps([
                        {"status": "approved", "channel": "Channel B", "title": "Track A", "yt_stats": {"score": 88}},
                        {"status": "rejected", "channel": "Channel B", "title": "Track B"},
                    ]),
                    encoding="utf-8",
                )
                pfile = Path("social_audit_prompts.json")
                pfile.write_text(
                    json.dumps({
                        "version": 1,
                        "guidelines": {"channel_b": {"tiktok": ["Vecchia regola TikTok"]}},
                    }),
                    encoding="utf-8",
                )

                class FakeResp:
                    parsed = pe.EvolvedGuidelines(
                        sections={"channel_b.tiktok": ["Metti query + genere nei primi 90 char"]},
                        change_summary="Hook TikTok più diretto per la ricerca.",
                    )
                    text = ""

                class FakeModels:
                    def generate_content(self, **kwargs):
                        return FakeResp()

                class FakeClient:
                    def __init__(self, api_key=None, **kwargs):
                        self.models = FakeModels()

                with patch.dict(os.environ, {"GOOGLE_API_KEY": "fake-key"}), patch.object(pe.genai, "Client", FakeClient):
                    res = pe.evolve_prompt_file("social", "social_audit_prompts.json", min_signals=1)

                self.assertIn("v2", res)
                updated = json.loads(pfile.read_text(encoding="utf-8"))
                self.assertEqual(updated["version"], 2)
                self.assertIn("Metti query", updated["guidelines"]["channel_b"]["tiktok"][0])
                self.assertEqual(updated["previous_snapshot"]["version"], 1)
            finally:
                os.chdir(cwd)



    def test_evolve_root_schema_preserves_top_examples_and_clean_rules(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                Path("history.json").write_text(
                    json.dumps([
                        {"status": "approved", "channel": "Channel B", "title": "Track A", "yt_stats": {"score": 90}},
                        {"status": "rejected", "channel": "Channel B", "title": "Track B"},
                    ]),
                    encoding="utf-8",
                )
                pfile = Path("prompts.json")
                pfile.write_text(
                    json.dumps({
                        "version": 2,
                        "songwriting": {
                            "channel_b": {
                                "learned_guidelines": ["Regola 1 (mai #fyp)"],
                                "top_examples": ["Ciao sono Enrico Papi Funk"],
                            }
                        },
                    }),
                    encoding="utf-8",
                )

                class FakeResp:
                    parsed = pe.EvolvedGuidelines(
                        sections={"songwriting.channel_b.learned_guidelines": ["Hook forte (mai #fyp) (regia: urlo)"]},
                        change_summary="Hook affinato.",
                    )
                    text = ""

                class FakeClient:
                    def __init__(self, api_key=None, **kwargs):
                        self.models = type("M", (), {"generate_content": lambda self, **kw: FakeResp()})()

                with patch.dict(os.environ, {"GOOGLE_API_KEY": "fake"}), patch.object(pe.genai, "Client", FakeClient):
                    res = pe.evolve_prompt_file("music", "prompts.json", min_signals=1)

                self.assertIn("v3", res)
                updated = json.loads(pfile.read_text(encoding="utf-8"))
                self.assertNotIn("guidelines", updated)
                self.assertEqual(updated["songwriting"]["channel_b"]["top_examples"], ["Ciao sono Enrico Papi Funk"])
                rule0 = updated["songwriting"]["channel_b"]["learned_guidelines"][0]
                self.assertIn("(mai #fyp)", rule0)
                self.assertNotIn("(regia:", rule0)
            finally:
                os.chdir(cwd)

if __name__ == "__main__":
    unittest.main()
