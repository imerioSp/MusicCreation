"""Verifica che gli helper condivisi dei test restino separati e organizzati.

Decisione di progetto (opzione A): gli helper ``_test_env``, ``_ai_guard`` e
``_main_fixtures`` vivono in ``tests/support/`` e mantengono responsabilità
distinte. In particolare solo ``_main_fixtures`` può importare ``main``, così
le suite che non ne hanno bisogno non pagano il costo (e i side-effect) di
quell'import.
"""
import ast
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SUPPORT_DIR = TESTS_DIR / "support"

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
    def test_support_package_exists(self):
        self.assertTrue((SUPPORT_DIR / "__init__.py").is_file())

    def test_helpers_exist_as_distinct_modules_in_support(self):
        for name in HELPERS:
            with self.subTest(helper=name):
                self.assertTrue((SUPPORT_DIR / name).is_file())
                self.assertFalse(
                    (TESTS_DIR / name).exists(),
                    f"{name} deve vivere solo in tests/support/",
                )

    def test_only_main_fixtures_imports_main(self):
        for name in HELPERS:
            with self.subTest(helper=name):
                modules = _imported_top_level_modules(SUPPORT_DIR / name)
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
                modules = _imported_top_level_modules(SUPPORT_DIR / name)
                self.assertNotIn("_main_fixtures", modules)

    def test_no_legacy_helper_imports_remain(self):
        legacy_modules = {
            "_test_env",
            "_ai_guard",
            "_main_fixtures",
            "tests._test_env",
            "tests._ai_guard",
            "tests._main_fixtures",
        }
        self_name = Path(__file__).name
        candidates = [TESTS_DIR / "__init__.py", *sorted(TESTS_DIR.glob("test_*.py"))]
        for path in candidates:
            if path.name == self_name:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module] if node.module else []
                else:
                    continue
                for module in names:
                    with self.subTest(file=path.name, module=module):
                        self.assertNotIn(
                            module,
                            legacy_modules,
                            f"{path.name} usa ancora il percorso legacy '{module}': "
                            "importare da tests.support",
                        )


if __name__ == "__main__":
    unittest.main()
