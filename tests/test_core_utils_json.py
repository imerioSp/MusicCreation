import json
import tempfile
import unittest
from pathlib import Path

from tests.support._test_env import install_test_env

install_test_env()

import core_utils as cu
import gmail_digest
import optimize_gmail_prompts
import optimize_prompts
import prompt_evolution
import social_apply
import social_audit
import yt_audit_common


SHARED_HELPER_MODULES = (
    gmail_digest,
    optimize_gmail_prompts,
    optimize_prompts,
    prompt_evolution,
    social_apply,
    social_audit,
    yt_audit_common,
)


class TestCoreUtilsJsonHelpers(unittest.TestCase):
    def test_load_json_returns_default_for_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "missing.json"
            self.assertEqual(cu.load_json(target, {"ok": True}), {"ok": True})

    def test_load_json_returns_default_for_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "corrupt.json"
            target.write_text("{broken", encoding="utf-8")
            self.assertEqual(cu.load_json(target, []), [])

    def test_load_json_backs_up_corrupt_file_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "corrupt.json"
            target.write_text("{broken", encoding="utf-8")
            with self.assertLogs("core_utils", level="WARNING"):
                self.assertEqual(cu.load_json(target, []), [])
            self.assertFalse(target.exists())
            backups = list(Path(tmp).glob("corrupt.json.corrupt-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), "{broken")

    def test_save_json_roundtrip_is_atomic(self):
        payload = {"emoji": "🔥", "items": [1, 2, 3]}
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            cu.save_json(target, payload)
            self.assertEqual(cu.load_json(target, {}), payload)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_modules_reuse_shared_json_helpers(self):
        for module in SHARED_HELPER_MODULES:
            with self.subTest(module=module.__name__):
                self.assertIs(module.load_json, cu.load_json)
                self.assertIs(module.save_json, cu.save_json)


if __name__ == "__main__":
    unittest.main()
