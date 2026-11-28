"""Verifica che gli helper condivisi dei test restino separati e organizzati.

Decisione di progetto (opzione B): ``_test_env`` e ``_ai_guard`` restano due
moduli distinti in ``tests/support/`` con responsabilità separate. ``_test_env``
si limita a preparare l'ambiente e non deve dipendere dalla guardia AI, così le
suite che non usano ``google.genai`` non la importano. La guardia AI resta
opzionale e importa ``google.genai`` solo in modo lazy dentro le sue funzioni.
Inoltre solo ``_main_fixtures`` può importare ``main``, così le suite che non ne
hanno bisogno non pagano il costo (e i side-effect) di quell'import.
"""
import ast
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SUPPORT_DIR = TESTS_DIR / "support"

HELPERS = ("_test_env.py", "_ai_guard.py", "_main_fixtures.py")
AI_ONLY_MODULES = {"google"}


class _ImportCollector(ast.NodeVisitor):
    """Raccoglie i moduli importati, opzionalmente ignorando funzioni/classi."""

    def __init__(self, top_level_only=False):
        self.top_level_only = top_level_only
        self.modules = set()

    def _add_import(self, node):
        for alias in node.names:
            self.modules.add(alias.name.split(".")[0])

    def visit_Import(self, node):
        self._add_import(node)

    def visit_ImportFrom(self, node):
        if node.module:
            self.modules.add(node.module.split(".")[0])

    def _visit_scope(self, node):
        if not self.top_level_only:
            self.generic_visit(node)

    visit_FunctionDef = _visit_scope
    visit_AsyncFunctionDef = _visit_scope
    visit_ClassDef = _visit_scope


def _imported_modules(path: Path, top_level_only=False):
    """Restituisce i nomi dei moduli importati dal file.

    Con ``top_level_only`` ignora gli import dentro funzioni e classi, utile
    per verificare che gli import pesanti restino lazy.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    collector = _ImportCollector(top_level_only=top_level_only)
    collector.visit(tree)
    return collector.modules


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
                modules = _imported_modules(SUPPORT_DIR / name)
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
                modules = _imported_modules(SUPPORT_DIR / name)
                self.assertNotIn("_main_fixtures", modules)

    def test_test_env_does_not_depend_on_ai_guard(self):
        modules = _imported_modules(SUPPORT_DIR / "_test_env.py")
        self.assertNotIn(
            "_ai_guard",
            modules,
            "_test_env deve restare indipendente dalla guardia AI",
        )

    def test_ai_guard_depends_on_test_env(self):
        modules = _imported_modules(SUPPORT_DIR / "_ai_guard.py")
        self.assertIn("_test_env", modules)

    def test_google_genai_imports_are_isolated_to_ai_guard(self):
        for name in HELPERS:
            if name == "_ai_guard.py":
                continue
            with self.subTest(helper=name):
                modules = _imported_modules(SUPPORT_DIR / name)
                self.assertFalse(
                    modules & AI_ONLY_MODULES,
                    f"{name} non deve importare google.genai: usare _ai_guard",
                )

    def test_ai_guard_imports_google_genai_lazily(self):
        modules = _imported_modules(SUPPORT_DIR / "_ai_guard.py")
        self.assertIn("google", modules)
        top_level_modules = _imported_modules(
            SUPPORT_DIR / "_ai_guard.py", top_level_only=True
        )
        self.assertNotIn(
            "google",
            top_level_modules,
            "google.genai deve essere importato solo dentro install_ai_guard",
        )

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
