import tempfile
import unittest
from pathlib import Path

import opencode_review_utils as utils


class TestIsCodeFile(unittest.TestCase):
    def test_code_extensions_and_exact_names(self):
        self.assertTrue(utils.is_code_file("main.py"))
        self.assertTrue(utils.is_code_file("tests/test_main.py"))
        self.assertTrue(utils.is_code_file(".github/workflows/run.yml"))
        self.assertTrue(utils.is_code_file("requirements.txt"))
        self.assertTrue(utils.is_code_file("vercel.json"))

    def test_excludes_previews_output_and_non_code(self):
        self.assertFalse(utils.is_code_file("yt_audit_previews/x.json"))
        self.assertFalse(utils.is_code_file("output/video.mp4"))
        self.assertFalse(utils.is_code_file("history.json"))
        self.assertFalse(utils.is_code_file(""))
        self.assertFalse(utils.is_code_file(None))


class TestExtractPythonImports(unittest.TestCase):
    def test_collects_plain_and_from_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod.py"
            path.write_text(
                "import os\n"
                "import package.submodule\n"
                "from core_utils import atomic_write_json\n"
                "from . import sibling\n",
                encoding="utf-8",
            )
            imports = utils.extract_python_imports(path)
        self.assertIn("os", imports)
        self.assertIn("package.submodule", imports)
        self.assertIn("package", imports)
        self.assertIn("submodule", imports)
        self.assertIn("core_utils", imports)
        self.assertIn("atomic_write_json", imports)
        self.assertIn("core_utils.atomic_write_json", imports)
        self.assertIn("sibling", imports)

    def test_tolerates_syntax_error_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.py"
            broken.write_text("def nope(:\n", encoding="utf-8")
            self.assertEqual(utils.extract_python_imports(broken), set())
        self.assertEqual(utils.extract_python_imports(Path(tmp) / "missing.py"), set())


class TestReviewReportParsing(unittest.TestCase):
    def test_extract_report_json_returns_first_valid_object(self):
        text = 'premessa\n{"summary_it": "ok", "applied_fixes": []}\nepilogo'
        self.assertEqual(utils.extract_report_json(text), {"summary_it": "ok", "applied_fixes": []})
        text_with_trailing_json = '{"summary_it": "ok"}\nlog: {"event": "done"}'
        self.assertEqual(utils.extract_report_json(text_with_trailing_json), {"summary_it": "ok"})
        self.assertIsNone(utils.extract_report_json("nessun json"))
        self.assertIsNone(utils.extract_report_json(""))
        self.assertIsNone(utils.extract_report_json('{"summary_it": rotto}'))

    def test_normalize_rejects_non_dict(self):
        self.assertEqual(utils.normalize_review_report(None), utils.default_review_report())
        self.assertEqual(utils.normalize_review_report("x"), utils.default_review_report())

    def test_normalize_tolerates_non_list_fields(self):
        raw = {
            "summary_it": "ok",
            "applied_fixes": {"non": "lista"},
            "structure_findings": "stringa",
            "decision_proposals": {"title": "non una lista"},
        }
        parsed = utils.normalize_review_report(raw)
        self.assertEqual(parsed["summary_it"], "ok")
        self.assertEqual(parsed["applied_fixes"], [])
        self.assertEqual(parsed["structure_findings"], [])
        self.assertEqual(parsed["decision_proposals"], [])

    def test_normalize_tolerates_non_list_proposal_options(self):
        raw = {
            "summary_it": "ok",
            "decision_proposals": [
                {"title": "Titolo", "context": "ctx", "options": {"A": "non lista"}},
            ],
        }
        self.assertEqual(utils.normalize_review_report(raw)["decision_proposals"], [])

    def test_normalize_sanitizes_proposals_and_lengths(self):
        raw = {
            "summary_it": "S" * 700,
            "applied_fixes": ["fix 1", " ", "fix 2", 3],
            "structure_findings": ["finding 1", ""],
            "tests_reviewed": "T" * 400,
            "decision_proposals": [
                {
                    "title": "Titolo valido",
                    "context": "C" * 400,
                    "options": [
                        {"key": "a", "label": "Opzione A", "description": "D" * 300},
                        {"label": "Opzione B"},
                        "non un dict",
                    ],
                    "recommended": "z",
                },
                {"title": "Solo una opzione", "options": [{"key": "A", "label": "A"}]},
                "non un dict",
            ],
        }
        parsed = utils.normalize_review_report(raw)
        self.assertEqual(len(parsed["summary_it"]), 600)
        self.assertEqual(parsed["applied_fixes"], ["fix 1", "fix 2", "3"])
        self.assertEqual(parsed["structure_findings"], ["finding 1"])
        self.assertEqual(len(parsed["tests_reviewed"]), 300)
        self.assertEqual(len(parsed["decision_proposals"]), 1)
        prop = parsed["decision_proposals"][0]
        self.assertEqual(prop["title"], "Titolo valido")
        self.assertEqual(len(prop["context"]), 300)
        self.assertEqual([o["key"] for o in prop["options"]], ["A", "B"])
        self.assertEqual(prop["recommended"], "A")
        self.assertEqual(len(prop["options"][0]["description"]), 220)

    def test_normalize_uses_custom_default_without_mutating_it(self):
        custom_default = {
            "summary_it": "Fallback custom",
            "applied_fixes": [],
            "structure_findings": [],
            "tests_reviewed": "",
            "decision_proposals": [],
        }
        parsed = utils.normalize_review_report(None, default=custom_default)
        self.assertEqual(parsed, custom_default)
        self.assertIsNot(parsed, custom_default)
        parsed["applied_fixes"].append("mutato")
        self.assertEqual(custom_default["applied_fixes"], [])

    def test_parse_review_report_prefers_file_and_falls_back_to_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            report.write_text(
                '{"summary_it": "Dal file", "structure_findings": ["Fix struttura"]}',
                encoding="utf-8",
            )
            parsed = utils.parse_review_report('{"summary_it": "Dallo stdout"}', report_file=str(report))
            self.assertEqual(parsed["summary_it"], "Dal file")
            self.assertEqual(parsed["structure_findings"], ["Fix struttura"])

            missing = Path(tmp) / "missing.json"
            parsed = utils.parse_review_report(
                'output\n{"summary_it": "Dallo stdout", "tests_reviewed": "OK"}',
                report_file=str(missing),
            )
            self.assertEqual(parsed["summary_it"], "Dallo stdout")
            self.assertEqual(parsed["tests_reviewed"], "OK")

    def test_parse_review_report_tolerates_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            report.write_text("{json rotto", encoding="utf-8")
            parsed = utils.parse_review_report(
                '{"summary_it": "Recuperato da stdout"}', report_file=str(report)
            )
        self.assertEqual(parsed["summary_it"], "Recuperato da stdout")

    def test_review_package_reexports_canonical_report_helpers(self):
        from review import parsing as review_parsing

        self.assertEqual(review_parsing.DEFAULT_REPORT_FILE, utils.DEFAULT_REPORT_FILE)
        self.assertIs(review_parsing.extract_report_json, utils.extract_report_json)
        self.assertIs(review_parsing.normalize_review_report, utils.normalize_review_report)
        self.assertIs(review_parsing.parse_review_report, utils.parse_review_report)
        self.assertEqual(review_parsing.DEFAULT_REPORT, utils.default_review_report())


class TestDiffFormatting(unittest.TestCase):
    def test_commit_touched_files_deduplicates_in_order(self):
        commits = [
            {"code_files": ["a.py", "b.py"]},
            {"code_files": ["b.py", "c.py"]},
        ]
        self.assertEqual(utils.commit_touched_files(commits), ["a.py", "b.py", "c.py"])
        self.assertEqual(utils.commit_touched_files([]), [])

    def test_format_commits_diff_context_includes_header_and_truncates(self):
        commits = [{
            "sha": "abc1234",
            "short_sha": "abc1234",
            "author": "dev",
            "subject": "Fix",
            "code_files": ["main.py"],
        }]
        out = utils.format_commits_diff_context(commits, "+x" * 5000, max_chars=2200)
        self.assertIn("COMMIT NON REVISIONATE:", out)
        self.assertIn("abc1234 (dev): Fix", out)
        self.assertIn("DIFF CODICE:", out)
        self.assertIn("diff troncato", out)
        self.assertEqual(utils.format_commits_diff_context([], "diff"), "")

    def test_format_pr_diff_context_includes_metadata_and_truncates(self):
        out = utils.format_pr_diff_context(
            pr_number="12",
            base_ref="main",
            code_files=["main.py", "tests/test_main.py"],
            commits_raw="abc Fix",
            diff_txt="+y" * 5000,
            max_chars=2200,
        )
        self.assertIn("PULL REQUEST #12 (base: main)", out)
        self.assertIn("FILE CODICE MODIFICATI (2): main.py, tests/test_main.py", out)
        self.assertIn("COMMIT NELLA PR:", out)
        self.assertIn("DIFF PULL REQUEST:", out)
        self.assertIn("diff troncato", out)

    def test_format_pr_diff_context_without_commits(self):
        out = utils.format_pr_diff_context(
            pr_number="",
            base_ref="main",
            code_files=["main.py"],
            commits_raw="",
            diff_txt="+z",
        )
        self.assertIn("PULL REQUEST #N/D", out)
        self.assertNotIn("COMMIT NELLA PR:", out)


if __name__ == "__main__":
    unittest.main()
