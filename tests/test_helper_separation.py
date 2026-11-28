"""Verifica che gli helper condivisi dei test restino separati.

Decisione di progetto (opzione A): ``_test_env``, ``_ai_guard`` e
``_main_fixtures`` mantengono responsabilità distinte. In particolare solo
``_main_fixtures`` può importare ``main``, così le suite che non ne hanno
bisogno non pagano il costo (e i side-effect) di quell'import.
"""
import ast
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

HELPERS = ("_test_env.py", "_ai_guard.py", "_main_fixtures.py")


def _imported_top_level_modules(path: Path):
    """Restituisce i nomi dei moduli importati a livello top-level del file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module.split(".")[0])
    return modules


class TestHelperSeparation(unittest.TestCase):
    def test_helpers_exist_as_distinct_modules(self):
        for name in HELPERS:
            with self.subTest(helper=name):
                self.assertTrue((TESTS_DIR / name).is_file())

    def test_only_main_fixtures_imports_main(self):
        for name in HELPERS:
            with self.subTest(helper=name):
                modules = _imported_top_level_modules(TESTS_DIR / name)
                if name == "_main_fixtures.py":
                    self.assertIn("main", modules)
                else:
                    self.assertNotIn(
                        "main",
                        modules,
                        f"{name} non deve importare main: usare _main_fixtures per quei test",
                    )

    def test_env_and_guard_do_not_import_main_fixtures(self):
        for name in ("_test_env.py", "_ai_guard.py"):
            with self.subTest(helper=name):
                modules = _imported_top_level_modules(TESTS_DIR / name)
                self.assertNotIn("_main_fixtures", modules)


if __name__ == "__main__":
    unittest.main()
