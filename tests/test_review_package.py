"""Test mirati per il package review/ (parsing, scoring e prompt)."""

import ast
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import opencode_reviewer as ocr
from review import parsing as review_parsing
from review import prompts as review_prompts
from review import scoring as review_scoring

REPO_ROOT = Path(__file__).resolve().parents[1]


def _top_level_defs(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


class TestReviewParsing(unittest.TestCase):
    def test_extract_report_json_ignores_noise_and_invalid_json(self):
        payload = {"summary_it": "Report trovato", "applied_fixes": ["Fix"]}
        self.assertEqual(review_parsing.extract_report_json(f"log prima\n{json.dumps(payload)}\nlog dopo"), payload)
        self.assertIsNone(review_parsing.extract_report_json("testo senza JSON"))
        self.assertIsNone(review_parsing.extract_report_json('{"summary_it": [broken]'))

    def test_normalize_review_report_filters_invalid_options_and_proposals(self):
        raw = {
            "summary_it": "  Riepilogo  ",
            "applied_fixes": [" Fix A ", " ", "Fix B"],
            "structure_findings": ["Accorpare helper"],
            "tests_reviewed": "Suite verde",
            "decision_proposals": [
                {
                    "title": "Proposta valida",
                    "context": "Contesto",
                    "options": [
                        {"key": "a", "label": "Prima", "description": "Opzione A"},
                        "non-dict",
                        {"key": "X", "label": "Seconda", "description": "Opzione B"},
                    ],
                    "recommended": "Z",
                },
                {"title": "Senza opzioni", "options": [{"key": "A", "label": "Unica"}]},
            ],
        }
        parsed = review_parsing.normalize_review_report(raw)
        self.assertEqual(parsed["summary_it"], "Riepilogo")
        self.assertEqual(parsed["applied_fixes"], ["Fix A", "Fix B"])
        self.assertEqual(len(parsed["decision_proposals"]), 1)
        prop = parsed["decision_proposals"][0]
        self.assertEqual(prop["recommended"], "A")
        self.assertEqual([o["key"] for o in prop["options"]], ["A", "X"])

    def test_normalize_review_report_defaults_on_non_dict(self):
        parsed = review_parsing.normalize_review_report(["non", "dict"])
        self.assertEqual(parsed, review_parsing.DEFAULT_REPORT)
        self.assertIsNot(parsed, review_parsing.DEFAULT_REPORT)

    def test_parse_review_report_reads_patched_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            report.write_text(json.dumps({"summary_it": "Dal file", "structure_findings": ["Fix struttura"]}), encoding="utf-8")
            with patch.object(ocr, "REPORT_FILE", str(report)):
                parsed = ocr.parse_review_report('{"summary_it":"Dallo stdout"}')
        self.assertEqual(parsed["summary_it"], "Dal file")
        self.assertEqual(parsed["structure_findings"], ["Fix struttura"])

    def test_parse_review_report_falls_back_to_stdout_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            with patch.object(ocr, "REPORT_FILE", str(missing)):
                parsed = ocr.parse_review_report('output\n{"summary_it":"Dallo stdout","tests_reviewed":"OK"}')
        self.assertEqual(parsed["summary_it"], "Dallo stdout")
        self.assertEqual(parsed["tests_reviewed"], "OK")


class TestReviewScoring(unittest.TestCase):
    def test_hours_since_iso_handles_z_suffix_and_invalid_values(self):
        now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(review_scoring.hours_since_iso("2026-01-02T09:00:00Z", now_utc=now), 3.0)
        self.assertEqual(review_scoring.hours_since_iso("2026-01-03T09:00:00Z", now_utc=now), 0.0)
        self.assertIsNone(review_scoring.hours_since_iso("non-iso", now_utc=now))
        self.assertIsNone(review_scoring.hours_since_iso("", now_utc=now))

    def test_capability_score_favors_coding_models_with_large_context(self):
        normal = review_scoring.estimate_model_capability_score("vendor/small-vl", effective_mode="all")
        coding = review_scoring.estimate_model_capability_score(
            "opencode/deepseek-v4-coder", effective_mode="all", metadata={"context_length": 1_000_000}
        )
        self.assertGreater(coding, normal)

    def test_history_adjustment_exploration_and_error_cooldown(self):
        now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
        bonus, note = review_scoring.compute_history_adjustment("model-a", {}, 3, now_utc=now)
        self.assertEqual(bonus, 7.5)
        self.assertIn("esplorazione", note)

        stats = {"model-b": {"runs": 10, "successes": 9, "tests_passed": 9, "avg_duration_s": 30.0,
                             "last_error_at": "2026-01-02T11:00:00Z"}}
        delta, note = review_scoring.compute_history_adjustment("model-b", stats, 10, now_utc=now)
        self.assertLess(delta, 0)
        self.assertIn("cooldown", note)

    def test_root_module_exposes_scoring_helpers(self):
        for name in (
            "_hours_since_iso",
            "_estimate_model_capability_score",
            "_compute_history_adjustment",
            "_llm_rerank_top_candidates",
        ):
            with self.subTest(helper=name):
                self.assertTrue(callable(getattr(ocr, name, None)))

    def test_llm_rerank_is_noop_when_disabled_or_without_key(self):
        candidates = [{"model": "m/a", "score": 10}, {"model": "m/b", "score": 9}]
        with patch.dict(os.environ, {"TESTING": "1", "GOOGLE_API_KEY": "test-key"}):
            self.assertEqual(
                review_scoring.llm_rerank_top_candidates(candidates, "pr", "ctx"),
                (["m/a", "m/b"], ""),
            )
        with patch.dict(os.environ, {"TESTING": "0", "OPENCODE_LLM_ROUTER": "1", "GOOGLE_API_KEY": ""}):
            self.assertEqual(
                review_scoring.llm_rerank_top_candidates(candidates, "pr", "ctx"),
                (["m/a", "m/b"], ""),
            )
        with patch.dict(os.environ, {"TESTING": "0", "OPENCODE_LLM_ROUTER": "1", "GOOGLE_API_KEY": "k"}):
            self.assertEqual(
                review_scoring.llm_rerank_top_candidates([candidates[0]], "pr", "ctx"),
                (["m/a"], ""),
            )


class TestReviewPrompts(unittest.TestCase):
    def test_prompt_uses_injected_report_file_and_repo_context(self):
        prompt = review_prompts.build_review_prompt(
            "all",
            report_file="custom_report.json",
            repo_inventory="INVENTARIO-FAKE",
            structure_diag="DIAGNOSTICA-FAKE",
        )
        self.assertIn("custom_report.json", prompt)
        self.assertIn("INVENTARIO-FAKE", prompt)
        self.assertIn("DIAGNOSTICA-FAKE", prompt)
        self.assertIn("structure_findings", prompt)

    def test_apply_prompt_includes_selected_option_details(self):
        proposal = {
            "title": "Titolo",
            "context": "Contesto",
            "options": [
                {"key": "A", "label": "Prima", "description": "Descrizione A"},
                {"key": "B", "label": "Seconda", "description": "Descrizione B"},
            ],
        }
        prompt = review_prompts.build_review_prompt("apply", proposal=proposal, selected_option="b")
        self.assertIn("OPZIONE SCELTA DALL'UTENTE: B", prompt)
        self.assertIn("Seconda", prompt)
        self.assertIn("Descrizione B", prompt)

    def test_root_prompt_wrapper_passes_report_file_and_diagnostics(self):
        with patch.object(ocr, "REPORT_FILE", "wrapper_report.json"), \
             patch.object(ocr, "build_repo_python_inventory", return_value="INV-WRAPPER"), \
             patch.object(ocr, "build_repo_structure_report", return_value="DIAG-WRAPPER"):
            prompt = ocr.build_review_prompt("all", commits_context="COMMITS-FAKE")
        self.assertIn("wrapper_report.json", prompt)
        self.assertIn("INV-WRAPPER", prompt)
        self.assertIn("DIAG-WRAPPER", prompt)
        self.assertIn("COMMITS-FAKE", prompt)

    def test_uses_repo_context_only_for_generic_mode(self):
        proposal = {"title": "T", "options": []}
        self.assertFalse(review_prompts.uses_repo_context("pr"))
        self.assertFalse(review_prompts.uses_repo_context("apply", proposal=proposal))
        self.assertFalse(review_prompts.uses_repo_context("custom", custom_instruction="istruzione"))
        self.assertTrue(review_prompts.uses_repo_context("all"))
        self.assertTrue(review_prompts.uses_repo_context("apply"))
        self.assertTrue(review_prompts.uses_repo_context("custom"))

    def test_root_prompt_wrapper_skips_repo_scan_for_specific_modes(self):
        proposal = {"title": "Titolo", "context": "Ctx", "options": [{"key": "A", "label": "A"}]}
        with patch.object(ocr, "build_repo_python_inventory") as inventory, \
             patch.object(ocr, "build_repo_structure_report") as structure:
            ocr.build_review_prompt("pr", pr_context="PR-CTX")
            ocr.build_review_prompt("apply", proposal=proposal, selected_option="A")
            ocr.build_review_prompt("custom", custom_instruction="Fai X")
        inventory.assert_not_called()
        structure.assert_not_called()

    def test_root_report_file_matches_package_default(self):
        self.assertEqual(ocr.REPORT_FILE, review_parsing.DEFAULT_REPORT_FILE)


class TestReviewPackageStructure(unittest.TestCase):
    def test_package_files_exist(self):
        for path in (
            "review/__init__.py",
            "review/parsing.py",
            "review/scoring.py",
            "review/prompts.py",
        ):
            with self.subTest(path=path):
                self.assertTrue((REPO_ROOT / path).is_file())

    def test_scoring_helpers_are_imported_not_redefined_in_entrypoint(self):
        defs = _top_level_defs(REPO_ROOT / "opencode_reviewer.py")
        for name in (
            "_hours_since_iso",
            "_estimate_model_capability_score",
            "_compute_history_adjustment",
            "_llm_rerank_top_candidates",
        ):
            with self.subTest(helper=name):
                self.assertNotIn(name, defs)

    def test_workflow_entrypoint_still_exists(self):
        workflow = (REPO_ROOT / ".github" / "workflows" / "opencode_review.yml").read_text(encoding="utf-8")
        self.assertIn("opencode_reviewer.py", workflow)
        self.assertTrue((REPO_ROOT / "opencode_reviewer.py").is_file())


if __name__ == "__main__":
    unittest.main()
