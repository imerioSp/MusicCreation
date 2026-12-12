import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOC = REPO_ROOT / "docs" / "gap-analysis-drive-notion-ime5.md"

# Percorsi citati nella gap analysis: se spariscono, il documento diventa falso.
DOCUMENTED_PATHS = (
    "drive_social_apply.py",
    "drive_social_audit.py",
    "ai_quality_tracker.py",
    "free_ai_router.py",
    "shorts_retention_engine.py",
    "analytics/dashboard.py",
    "ai/retry.py",
    "tests/test_analytics_dashboard.py",
    "tests/test_ai_budget_monitor.py",
)

CORRECTIONS = (
    "obsoleta",
    "non l'implementazione",
    "non di previsione",
)


class TestGapAnalysisDocument(unittest.TestCase):
    def test_document_exists(self):
        self.assertTrue(DOC.is_file(), "Manca docs/gap-analysis-drive-notion-ime5.md")

    def test_all_documented_paths_exist(self):
        text = DOC.read_text(encoding="utf-8")
        for rel in DOCUMENTED_PATHS:
            with self.subTest(path=rel):
                self.assertIn(f"`{rel}", text)
                self.assertTrue(
                    (REPO_ROOT / rel).exists(),
                    f"Il documento cita '{rel}' che non esiste più nel repo",
                )

    def test_document_marks_stale_notion_claims_as_corrected(self):
        text = DOC.read_text(encoding="utf-8")
        for correction in CORRECTIONS:
            with self.subTest(correction=correction):
                self.assertIn(correction, text)

    def test_known_gaps_are_tracked(self):
        text = DOC.read_text(encoding="utf-8")
        for gap in ("GAP-01", "GAP-02", "GAP-03", "GAP-04", "GAP-05"):
            with self.subTest(gap=gap):
                self.assertIn(gap, text)


if __name__ == "__main__":
    unittest.main()
