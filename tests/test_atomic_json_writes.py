import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "test-tg")
os.environ.setdefault("TELEGRAM_CHAT_ID", "12345")
os.environ.setdefault("GMAIL_CLIENT_ID", "test-cid")
os.environ.setdefault("GMAIL_CLIENT_SECRET", "test-csec")
os.environ.setdefault("MAIL_ID", "m_test_1")

import core_utils as cu
import generate_ideas as gi
import gmail_digest as gd
import optimize_gmail_prompts as ogp
import social_apply as sa


class TestAtomicJsonWrites(unittest.TestCase):
    def _roundtrip(self, writer, target):
        payload = {"emoji": "🔥", "nested": {"items": [1, 2, 3]}}
        writer(target, payload)
        self.assertEqual(json.loads(Path(target).read_text(encoding="utf-8")), payload)
        self.assertEqual(list(Path(target).parent.glob("*.tmp")), [])

    def test_gmail_digest_save_json_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._roundtrip(gd.save_json, os.path.join(tmp, "state.json"))

    def test_generate_ideas_save_history_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "history.json")
            payload = {"emoji": "🔥", "nested": {"items": [1, 2, 3]}}
            with patch.object(gi, "HISTORY_FILE", target):
                gi.save_history(payload)
            self.assertEqual(json.loads(Path(target).read_text(encoding="utf-8")), payload)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_social_apply_save_json_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._roundtrip(sa.save_json, os.path.join(tmp, "proposals.json"))

    def test_optimize_gmail_prompts_save_json_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._roundtrip(ogp.save_json, os.path.join(tmp, "prompts.json"))

    def test_atomic_write_failure_keeps_previous_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "state.json"
            target.write_text('{"version": 1}', encoding="utf-8")
            with patch("core_utils.json.dump", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    cu.atomic_write_json(target, {"version": 2})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"version": 1})
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
