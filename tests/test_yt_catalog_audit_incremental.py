import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ["TESTING"] = "1"

import yt_catalog_audit as yca


class TestYtCatalogAuditIncremental(unittest.TestCase):
    def test_save_proposal_incremental_persists_immediately_and_updates_by_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_file = Path(tmp) / "yt_audit_proposals.json"

            p1 = {
                "proposal_id": "prop_1",
                "channel": "channel_a",
                "video_id": "vid_101",
                "mode": "sleeping_gem",
                "status": "pending",
                "proposed": {"title": "Boza Nuova Titolo CTR"},
            }
            saved1 = yca.save_proposal_incremental(p1, proposals_file=p_file)
            self.assertEqual(saved1["proposal_id"], "prop_1")
            self.assertTrue(p_file.is_file())

            rows_after_1 = json.loads(p_file.read_text(encoding="utf-8"))
            self.assertEqual(len(rows_after_1), 1)
            self.assertEqual(rows_after_1[0]["proposal_id"], "prop_1")

            p2 = {
                "proposal_id": "prop_2",
                "channel": "channel_b",
                "video_id": "vid_202",
                "mode": "cannibalization",
                "status": "pending",
            }
            yca.save_proposal_incremental(p2, proposals_file=p_file)
            rows_after_2 = json.loads(p_file.read_text(encoding="utf-8"))
            self.assertEqual(len(rows_after_2), 2)

            p1_updated = {
                "proposal_id": "prop_1",
                "channel": "channel_a",
                "video_id": "vid_101",
                "mode": "sleeping_gem",
                "telegram_sent": True,
            }
            yca.save_proposal_incremental(p1_updated, proposals_file=p_file)
            rows_after_3 = json.loads(p_file.read_text(encoding="utf-8"))
            self.assertEqual(len(rows_after_3), 2)
            by_id = {r["proposal_id"]: r for r in rows_after_3}
            self.assertTrue(by_id["prop_1"].get("telegram_sent"))
            self.assertEqual(by_id["prop_1"]["proposed"]["title"], "Boza Nuova Titolo CTR")

    def test_call_with_timeout_aborts_stalled_call(self):
        def _slow():
            time.sleep(0.4)
            return "late"

        with self.assertRaises(TimeoutError):
            yca._call_with_timeout(_slow, 0.05)

    def test_git_push_incremental_is_noop_in_testing_mode(self):
        self.assertFalse(yca._git_push_incremental(["yt_audit_proposals.json"], "test msg"))

    def test_main_persists_and_pushes_before_sending_telegram_and_workflow_commits_always(self):
        src = Path("yt_catalog_audit.py").read_text(encoding="utf-8")
        main_part = src.split("def main():", 1)[1]
        self.assertIn("_audit_start_mono = time.monotonic()", main_part)
        self.assertLess(
            main_part.index("save_proposal_incremental(record"),
            main_part.index("send_proposal_card(record)"),
        )
        self.assertLess(
            main_part.index("_git_push_incremental("),
            main_part.index("send_proposal_card(record)"),
        )

        wf = Path(".github/workflows/yt_catalog_audit.yml").read_text(encoding="utf-8")
        self.assertIn("timeout-minutes: 18", wf)
        self.assertIn("if: always()", wf)
        self.assertIn("YT_AUDIT_PUSH_EACH_PROPOSAL", wf)

    def test_workflow_budget_is_strictly_below_step_timeout(self):
        import re
        wf = Path(".github/workflows/yt_catalog_audit.yml").read_text(encoding="utf-8")
        step_m = int(re.search(r"- name: Run YouTube Catalog Audit\n\s+timeout-minutes:\s*(\d+)", wf).group(1))
        bud_s = int(re.search(r'YT_AUDIT_TIME_BUDGET_S:\s*"(\d+)"', wf).group(1))
        vid_s = int(re.search(r'YT_AUDIT_PER_VIDEO_TIMEOUT_S:\s*"(\d+)"', wf).group(1))
        self.assertLess(bud_s + vid_s, step_m * 60)

    def test_call_with_timeout_does_not_hang_interpreter_exit(self):
        import re
        import subprocess
        import sys
        import textwrap

        code = textwrap.dedent(
            """
            import os, time
            os.environ['TESTING'] = '1'
            import yt_catalog_audit as yca

            def _stuck():
                time.sleep(30)

            t0 = time.monotonic()
            try:
                yca._call_with_timeout(_stuck, 0.05)
            except TimeoutError:
                pass
            call_elapsed = time.monotonic() - t0

            assert yca._TIMED_OUT_CALLS >= 1
            # Misurato qui dentro: l'avvio dell'interprete e l'import non contano
            # e non rendono il test flaky sotto carico. Stampa il valore per il check esterno.
            print(f"CALL_ELAPSED={call_elapsed:.3f}")
            """
        ).strip()
        t0 = time.monotonic()
        res = subprocess.run([sys.executable, "-c", code], timeout=5, capture_output=True, text=True)
        elapsed = time.monotonic() - t0
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        # Il processo deve uscire senza restare appeso al thread scaduto: resta sotto il timeout di 5s
        # del subprocess, con margine per l'avvio dell'interprete sotto carico.
        self.assertLess(elapsed, 4.5, msg=f"uscita lenta: {elapsed:.2f}s")
        # La chiamata in sé deve scadere subito (timeout 0.05s), misurata nel sottoprocesso.
        match = re.search(r"CALL_ELAPSED=([\d.]+)", res.stdout or "")
        self.assertIsNotNone(match, msg=res.stdout)
        self.assertLess(float(match.group(1)), 2.0)


if __name__ == "__main__":
    unittest.main()
