import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import core_utils as cu
import social_apply
import state_paths


class TestStatePaths(unittest.TestCase):
    def test_default_keeps_historical_root_paths(self):
        with patch.dict(os.environ, {"STATE_DIR": ""}, clear=False):
            self.assertEqual(state_paths.get_state_dir(), Path("."))
            for name in state_paths.STATE_FILE_NAMES:
                with self.subTest(file=name):
                    self.assertEqual(state_paths.state_path(name), name)
            self.assertEqual(state_paths.HISTORY_FILE, "history.json")
            self.assertEqual(state_paths.PENDING_EMAILS_FILE, "pending_emails.json")

    def test_missing_env_var_keeps_state_in_repository_root(self):
        env = {k: v for k, v in os.environ.items() if k != "STATE_DIR"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(state_paths.get_state_dir(), Path("."))
            for name in state_paths.STATE_FILE_NAMES:
                with self.subTest(file=name):
                    self.assertEqual(state_paths.state_path(name), name)
                    self.assertFalse(
                        state_paths.state_path(name).startswith("state/"),
                        f"{name} non deve migrare in state/ (migrazione rinviata)",
                    )

    def test_no_workflow_forces_state_dir_migration(self):
        repo_root = Path(__file__).resolve().parents[1]
        workflows = repo_root / ".github" / "workflows"
        self.assertTrue(workflows.is_dir())
        for wf in sorted(workflows.glob("*.yml")):
            with self.subTest(workflow=wf.name):
                self.assertNotIn("STATE_DIR", wf.read_text(encoding="utf-8"))

    def test_state_dir_env_relocates_paths(self):
        with patch.dict(os.environ, {"STATE_DIR": "state"}, clear=False):
            self.assertEqual(state_paths.get_state_dir(), Path("state"))
            self.assertEqual(
                state_paths.state_path("history.json"),
                str(Path("state") / "history.json"),
            )
            self.assertEqual(state_paths.state_path("history.json"), "state/history.json")

    def test_absolute_state_dir_is_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"STATE_DIR": tmp}, clear=False):
                self.assertEqual(
                    state_paths.state_path("seen_comments.json"),
                    str(Path(tmp) / "seen_comments.json"),
                )

    def test_blank_or_dot_state_dir_falls_back_to_root(self):
        for value in ("", "   ", "."):
            with self.subTest(value=value), patch.dict(os.environ, {"STATE_DIR": value}, clear=False):
                self.assertEqual(state_paths.state_path("prompts.json"), "prompts.json")

    def test_state_path_accepts_path_objects_and_rejects_empty_names(self):
        with patch.dict(os.environ, {"STATE_DIR": ""}, clear=False):
            self.assertEqual(state_paths.state_path(Path("prompts.json")), "prompts.json")
        with self.assertRaises(ValueError):
            state_paths.state_path("")

    def test_resolving_paths_has_no_filesystem_side_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            with patch.dict(os.environ, {"STATE_DIR": str(state_dir)}, clear=False):
                resolved = state_paths.state_path("history.json")
            self.assertEqual(resolved, str(state_dir / "history.json"))
            self.assertFalse(state_dir.exists())

    def test_is_state_file_uses_basename(self):
        self.assertTrue(state_paths.is_state_file("history.json"))
        self.assertTrue(state_paths.is_state_file("state/history.json"))
        self.assertFalse(state_paths.is_state_file("main.py"))

    def test_known_constants_are_exposed_in_state_files_mapping(self):
        for basename in state_paths.STATE_FILE_NAMES:
            stem = Path(basename).stem
            with self.subTest(file=basename):
                self.assertIn(stem, state_paths.STATE_FILES)
                self.assertEqual(state_paths.STATE_FILES[stem], state_paths.state_path(basename))

    def test_core_utils_reexports_state_helpers(self):
        self.assertIs(cu.state_path, state_paths.state_path)
        self.assertIs(cu.get_state_dir, state_paths.get_state_dir)

    def test_modules_resolve_paths_from_state_dir_at_import(self):
        try:
            with patch.dict(os.environ, {"STATE_DIR": "state"}, clear=False):
                reloaded = importlib.reload(social_apply)
                self.assertEqual(
                    reloaded.PROPOSALS_FILE,
                    str(Path("state") / "social_audit_proposals.json"),
                )
        finally:
            importlib.reload(social_apply)
        self.assertEqual(social_apply.PROPOSALS_FILE, "social_audit_proposals.json")


if __name__ == "__main__":
    unittest.main()
