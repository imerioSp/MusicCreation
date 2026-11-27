import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "test-tg")
os.environ.setdefault("TELEGRAM_CHAT_ID", "12345")
os.environ.setdefault("GMAIL_CLIENT_ID", "test-cid")
os.environ.setdefault("GMAIL_CLIENT_SECRET", "test-csec")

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
