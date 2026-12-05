import unittest, tempfile, json, os
from pathlib import Path

from tests.support._test_env import install_test_env
install_test_env()

import ai_quality_tracker as aqt


class TestQualityTrackerDefer(unittest.TestCase):
    def test_defer_writes_flushes_once(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ai_quality_history.json"
            # reset global state
            aqt._DEFER_WRITES = False
            aqt._DIRTY_PATHS.clear()
            aqt._MEM_CACHE.clear()
            aqt.set_defer_writes(True)
            try:
                aqt.record_run(task_kind="text", provider="gemini", model_id="m1", quality_score=90, history_file=path)
                aqt.record_run(task_kind="text", provider="gemini", model_id="m1", quality_score=80, history_file=path)
                # not written yet
                self.assertFalse(path.exists())
                aqt.flush_quality_history(path)
                self.assertTrue(path.exists())
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data["model_quality"]["text|gemini|m1"]["runs"], 2)
            finally:
                aqt.set_defer_writes(False)
                aqt._DIRTY_PATHS.clear()
                aqt._MEM_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
