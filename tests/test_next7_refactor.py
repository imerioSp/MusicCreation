import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import prompt_adapter
import prompt_evolution
import prompt_registry


class TestNext7Refactor(unittest.TestCase):
    def test_prompt_adapter_deduplicates_runtime_hints_and_json_contract(self):
        with tempfile.TemporaryDirectory() as td:
            qfile = Path(td) / "q.json"
            qfile.write_text(
                json.dumps(
                    {
                        "prompt_quality": {
                            "text|open_weights_general|test/free-model": {
                                "runs": 5,
                                "avg_quality": 52.0,
                                "schema_failures": 3,
                                "low_quality_runs": 3,
                                "high_latency_runs": 0,
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch("ai_quality_tracker.QUALITY_HISTORY_FILE", str(qfile)):
                with mock.patch.dict("os.environ", {"AI_QUALITY_TRACKER_FORCE": "1"}):
                    sys_from_registry = prompt_registry.compose_system_prompt(
                        "social_audit.analyze",
                        variables={"artist": "ItPhonk", "platform": "INSTAGRAM"},
                        model_id="test/free-model",
                        prompt_profile="open_weights_general",
                        include_learned=False,
                        include_runtime_hints=True,
                    )
                    adapted = prompt_adapter.adapt_api_prompt(
                        "test/free-model",
                        system_instruction=sys_from_registry,
                        user_content="caption test",
                        wants_json=True,
                        task_kind="text",
                        provider="openrouter_free",
                    )
        self.assertEqual(adapted["system_instruction"].count("ADATTAMENTO QUALITÀ STORICA: nei run precedenti"), 1)
        self.assertNotIn("VINCOLO FORMATO:", adapted["system_instruction"])

    def test_sync_system_prompts_from_quality_history_updates_learned_rules(self):
        with tempfile.TemporaryDirectory() as td:
            qfile = Path(td) / "q.json"
            rfile = Path(td) / "sp.json"
            qfile.write_text(
                json.dumps(
                    {
                        "prompt_quality": {
                            "text|default|m1": {
                                "task_kind": "text",
                                "runs": 4,
                                "schema_failures": 2,
                                "high_latency_runs": 2,
                                "low_quality_runs": 0,
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            rfile.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "global_rules": ["R1"],
                        "prompts": {"demo": {"task_kind": "text", "system_template": "Demo"}},
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.dict("os.environ", {"AI_QUALITY_TRACKER_FORCE": "1"}):
                msg = prompt_evolution.sync_system_prompts_from_quality_history(
                    quality_file=str(qfile),
                    registry_path=str(rfile),
                )
            updated = json.loads(rfile.read_text(encoding="utf-8"))
            self.assertIn("v2", msg)
            self.assertIn("text", updated["learned_runtime_rules"])

            composed = prompt_registry.compose_system_prompt(
                "demo",
                registry_path=str(rfile),
                include_learned=False,
                include_runtime_hints=False,
            )
            self.assertIn("OTTIMIZZAZIONI APPRESE DA STORICO QUALITÀ", composed)


if __name__ == "__main__":
    unittest.main()
