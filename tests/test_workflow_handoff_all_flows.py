import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import install_test_env

install_test_env()

import drive_social_audit as dsa
from scripts import workflow_handoff as whf


class TestWorkflowHandoffAllFlows(unittest.TestCase):
    def test_budget_guard_checkpoint_and_extra_outputs(self):
        with whf.BudgetGuard(soft_budget_s=0.01, hard_budget_s=0.0) as guard:
            guard.start_ts -= 1.0
            with self.assertRaises(whf.TimeBudgetExceeded) as ctx:
                guard.check("billing")
        self.assertEqual(ctx.exception.phase, "billing")

        with tempfile.TemporaryDirectory() as tmp:
            cp_file = Path(tmp) / "cp.json"
            out_file = Path(tmp) / "gh_out.txt"
            whf.save_checkpoint(cp_file, {"digest_sent": True})
            self.assertTrue(whf.load_checkpoint(cp_file, max_age_s=3600)["digest_sent"])
            whf.clear_checkpoint(cp_file)
            self.assertFalse(cp_file.exists())

            whf.write_github_handoff_outputs(
                needs_continue=True, next_hop=2, phase="video:v1", extra_outputs={"remaining_proposals": 5}, output_path=str(out_file)
            )
            txt = out_file.read_text(encoding="utf-8")
            self.assertIn("needs_continue=true\n", txt)
            self.assertIn("next_hop=2\n", txt)
            self.assertIn("remaining_proposals=5\n", txt)

    def test_all_long_workflows_have_handoff_and_actions_write(self):
        specs = [
            ("yt_catalog_audit.yml", "run_yt_audit", "yt_catalog_audit.yml/dispatches"),
            ("drive_social_audit.yml", "run_drive_audit", "drive_social_audit.yml/dispatches"),
            ("social_audit.yml", "run_social_audit", "social_audit.yml/dispatches"),
        ]
        wf_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        for fname, step_id, dispatch_sub in specs:
            with self.subTest(workflow=fname):
                txt = (wf_dir / fname).read_text(encoding="utf-8")
                self.assertIn("actions: write", txt)
                self.assertIn("continuation_hop:", txt)
                self.assertIn(f"id: {step_id}", txt)
                self.assertIn(f"steps.{step_id}.outputs.needs_continue == 'true'", txt)
                self.assertIn(dispatch_sub, txt)
                self.assertIn("if: always()", txt)

    def test_drive_social_audit_pauses_and_resumes_without_rescanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp_f, prop_f, hist_f, gh_out = (str(Path(tmp) / n) for n in ("drive_cp.json", "drive_props.json", "drive_hist.json", "gh_out.txt"))
            folders = [{"Name": "Track_A", "ModTime": "2026-12-08T10:00:00Z"}, {"Name": "Track_B", "ModTime": "2026-12-07T10:00:00Z"}]
            cand_a = {"id": "drv_a", "dedup_key": "k_a", "title": "Track A", "artist": "Channel B", "channel": "channel_b", "root": "Suno_Viral_Agent", "folder": "Track_A", "video_name": "short_18s.mp4"}
            cand_b = {"id": "drv_b", "dedup_key": "k_b", "title": "Track B", "artist": "Channel B", "channel": "channel_b", "root": "Suno_Viral_Agent", "folder": "Track_B", "video_name": "short_18s.mp4"}
            slots = {"social_at": "2026-12-10T18:00:00Z", "social_label": "Gio 18:00", "yt_at": "2026-12-10T19:00:00Z", "yt_label": "Gio 19:00"}

            def fake_lsjson(remote_path, dirs_only=False, files_only=False):
                return list(folders) if dirs_only else [{"Name": "short_18s.mp4", "ID": "file_1"}]

            def pause_on_b(self_guard, phase):
                if "Track_B" in phase:
                    raise whf.TimeBudgetExceeded(phase, 541.0, hard=False)

            env0 = {"CONTINUATION_HOP": "0", "MAX_CONTINUATION_HOPS": "4", "DRIVE_AUDIT_SOFT_BUDGET_S": "540", "DRIVE_AUDIT_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env0, clear=False), \
                 patch.object(dsa, "CHECKPOINT_FILE", cp_f), patch.object(dsa, "PROPOSALS_FILE", prop_f), patch.object(dsa, "HISTORY_FILE", hist_f), \
                 patch.object(dsa, "get_drive_roots", return_value=["Suno_Viral_Agent"]), \
                 patch.object(dsa, "_detect_available_buffer_services", return_value={"channel_b": {"tiktok"}}), \
                 patch.object(dsa, "_detect_yt_channels_ready", return_value=set()), \
                 patch.object(dsa, "_rclone_lsjson", side_effect=fake_lsjson), \
                 patch.object(dsa, "extract_candidates_from_folder", side_effect=lambda r, d, f, read_text_fn=None: [cand_a] if d == "Track_A" else [cand_b]), \
                 patch.object(dsa, "check_platform_availability", return_value=["tiktok"]), \
                 patch.object(dsa, "_compute_social_slots", return_value=slots), \
                 patch.object(dsa, "_send_telegram"), \
                 patch.object(whf.BudgetGuard, "check", pause_on_b):
                props0 = dsa.run_audit(max_proposals=4)

            self.assertEqual([p["id"] for p in props0], ["drv_a"])
            self.assertTrue(Path(cp_f).is_file())
            self.assertIn("needs_continue=true", Path(gh_out).read_text(encoding="utf-8"))

            Path(gh_out).write_text("", encoding="utf-8")
            seen = []
            env1 = {"CONTINUATION_HOP": "1", "MAX_CONTINUATION_HOPS": "4", "DRIVE_AUDIT_SOFT_BUDGET_S": "540", "DRIVE_AUDIT_HARD_BUDGET_S": "0", "GITHUB_OUTPUT": gh_out}
            with patch.dict(os.environ, env1, clear=False), \
                 patch.object(dsa, "CHECKPOINT_FILE", cp_f), patch.object(dsa, "PROPOSALS_FILE", prop_f), patch.object(dsa, "HISTORY_FILE", hist_f), \
                 patch.object(dsa, "get_drive_roots", return_value=["Suno_Viral_Agent"]), \
                 patch.object(dsa, "_detect_available_buffer_services", return_value={"channel_b": {"tiktok"}}), \
                 patch.object(dsa, "_detect_yt_channels_ready", return_value=set()), \
                 patch.object(dsa, "_rclone_lsjson", side_effect=fake_lsjson), \
                 patch.object(dsa, "extract_candidates_from_folder", side_effect=lambda r, d, f, read_text_fn=None: (seen.append(d), [cand_a] if d == "Track_A" else [cand_b])[1]), \
                 patch.object(dsa, "check_platform_availability", return_value=["tiktok"]), \
                 patch.object(dsa, "_compute_social_slots", return_value=slots), \
                 patch.object(dsa, "_send_telegram"):
                props1 = dsa.run_audit(max_proposals=3)

            self.assertEqual(seen, ["Track_B"])
            self.assertEqual([p["id"] for p in props1], ["drv_b"])
            self.assertFalse(Path(cp_f).exists())
            self.assertIn("needs_continue=false", Path(gh_out).read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main()
