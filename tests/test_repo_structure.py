import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

REMOVED_PLACEHOLDERS = (
    "Commento",
    "Copertina",
    "Miniatura",
    "Monetizzazione",
)


class TestRootPlaceholdersRemoved(unittest.TestCase):
    def test_empty_placeholder_files_are_not_reintroduced(self):
        for name in REMOVED_PLACEHOLDERS:
            with self.subTest(placeholder=name):
                self.assertFalse(
                    (REPO_ROOT / name).exists(),
                    f"Il placeholder vuoto '{name}' non deve tornare nella radice del repo",
                )


if __name__ == "__main__":
    unittest.main()
