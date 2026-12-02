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

    def test_upsert_json_list_record_insert_update_and_no_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "items.json"
            rec1 = {"id": "1", "status": "pending", "value": 1}
            out1 = cu.upsert_json_list_record(
                target, rec1, defaults={"status": "pending"}, match_fn=lambda c, r: c.get("id") == r.get("id")
            )
            self.assertEqual(out1["id"], "1")
            out2 = cu.upsert_json_list_record(
                target, {"id": "1", "status": "applied"}, defaults={"status": "pending"}, match_fn=lambda c, r: c.get("id") == r.get("id")
            )
            self.assertEqual(out2["status"], "applied")
            self.assertEqual(out2["value"], 1)
            rows = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "applied")

    def test_upsert_json_list_record_invalid_input_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "items.json"
            target.write_text("{broken", encoding="utf-8")
            self.assertEqual(cu.upsert_json_list_record(target, "not-a-dict"), {})
            out = cu.upsert_json_list_record(
                target, {"id": "x"}, defaults={"status": "pending"}, match_fn=lambda c, r: c.get("id") == r.get("id")
            )
            self.assertEqual(out["status"], "pending")
            rows = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
