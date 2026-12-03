"""Verifica la migrazione graduale degli helper YouTube nel package ``yt_audit``.

La scelta di progetto (opzione A) mantiene gli entrypoint ``yt_*`` nella radice
per non rompere workflow e comandi esistenti, mentre gli helper condivisi
vivono nel package ``yt_audit``. I moduli root ``yt_audit_common``,
``yt_analytics_client`` e ``yt_description`` sono wrapper intenzionali di
compatibilità: gli import storici devono continuare a funzionare e puntare agli
stessi oggetti dell'implementazione.
"""
import ast
import unittest
from pathlib import Path

from tests.support._test_env import install_test_env

install_test_env()

import yt_analytics_client as ytac_wrapper
import yt_audit.analytics_client as ytac_impl
import yt_audit.common as yac_impl
import yt_audit.description as ydesc_impl
import yt_audit_common as yac_wrapper
import yt_description as ydesc_wrapper

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = REPO_ROOT / "yt_audit"

HELPER_WRAPPERS = {
    "yt_analytics_client.py": "yt_audit.analytics_client",
    "yt_audit_common.py": "yt_audit.common",
    "yt_description.py": "yt_audit.description",
}

ENTRYPOINTS = (
    "yt_catalog_audit.py",
    "yt_catalog_apply.py",
    "yt_playlist_audit.py",
    "yt_playlist_apply.py",
    "yt_schedule_audit.py",
    "yt_schedule_apply.py",
    "yt_launch_express_check.py",
)

REEXPORTED_NAMES = {
    "yt_analytics_client": (
        ytac_wrapper,
        ytac_impl,
        (
            "ANALYTICS_METRICS",
            "get_youtube_analytics_service",
            "fetch_video_analytics_by_channel",
            "fetch_all_channels_analytics",
            "diagnose_video_bottleneck",
            "enrich_catalog_with_analytics",
        ),
    ),
    "yt_audit_common": (
        yac_wrapper,
        yac_impl,
        (
            "PROPOSALS_FILE",
            "HISTORY_FILE",
            "PROMPTS_FILE",
            "PREVIEWS_DIR",
            "days_since",
            "get_youtube_service",
            "sanitize_title",
            "sanitize_description",
            "sanitize_tags",
            "tg_post_safe",
            "load_json",
            "save_json",
        ),
    ),
    "yt_description": (
        ydesc_wrapper,
        ydesc_impl,
        (
            "MAX_DESCRIPTION_CHARS",
            "AI_DISCLOSURE_NOTE",
            "AI_DISCLOSURE_MARKERS",
            "has_ai_disclosure",
            "sanitize_youtube_description",
        ),
    ),
}


def _imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


class TestYtAuditPackage(unittest.TestCase):
    def test_package_and_helper_modules_exist(self):
        self.assertTrue((PACKAGE_DIR / "__init__.py").is_file())
        for name in ("analytics_client.py", "common.py", "description.py"):
            with self.subTest(module=name):
                self.assertTrue((PACKAGE_DIR / name).is_file())

    def test_root_wrappers_reexport_same_objects(self):
        for module_name, (wrapper, implementation, names) in REEXPORTED_NAMES.items():
            for name in names:
                with self.subTest(module=module_name, name=name):
                    self.assertIs(
                        getattr(wrapper, name),
                        getattr(implementation, name),
                        f"{module_name}.{name} deve essere lo stesso oggetto di "
                        f"yt_audit.{module_name.replace('yt_', '')}.{name}",
                    )

    def test_root_wrappers_import_from_package(self):
        for wrapper_name, package_module in HELPER_WRAPPERS.items():
            with self.subTest(wrapper=wrapper_name):
                modules = _imported_modules(REPO_ROOT / wrapper_name)
                self.assertIn(package_module, modules)

    def test_root_wrappers_document_intentional_compatibility_role(self):
        for wrapper_name in HELPER_WRAPPERS:
            with self.subTest(wrapper=wrapper_name):
                text = (REPO_ROOT / wrapper_name).read_text(encoding="utf-8")
                lower = text.lower()
                self.assertIn("intenzional", lower)
                self.assertIn("compatibil", lower)
                self.assertIn("non accorpar", lower)

    def test_entrypoint_scripts_stay_in_root(self):
        for name in ENTRYPOINTS:
            with self.subTest(entrypoint=name):
                self.assertTrue((REPO_ROOT / name).is_file())
                self.assertFalse(
                    (PACKAGE_DIR / name).exists(),
                    f"{name} e' un entrypoint di workflow: deve restare nella radice",
                )


if __name__ == "__main__":
    unittest.main()
