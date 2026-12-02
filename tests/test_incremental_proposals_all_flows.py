import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate_ideas as gi
import yt_playlist_audit as ypa
import drive_social_audit as dsa


class TestIncrementalProposalsAllFlows(unittest.TestCase):
    def test_generate_ideas_persists_incrementally_to_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "history.json"
            i1 = {"id": "100_1", "title": "Idea Uno", "status": "proposed"}
            i2 = {"id": "100_2", "title": "Idea Due", "status": "proposed"}
            gi.save_idea_incremental(i1, history_file=hfile)
            self.assertEqual(len(json.loads(hfile.read_text(encoding="utf-8"))), 1)

            gi.save_idea_incremental(i2, history_file=hfile)
            rows = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertEqual([r["id"] for r in rows], ["100_1", "100_2"])

            # Aggiornamento per id non duplica
            gi.save_idea_incremental({"id": "100_1", "title": "Idea Uno", "status": "approved"}, history_file=hfile)
            rows2 = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertEqual(len(rows2), 2)
            self.assertEqual(rows2[0]["status"], "approved")

    def test_playlist_and_drive_social_persist_incrementally(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_pl = Path(tmp) / "pl_props.json"
            p_ds = Path(tmp) / "ds_props.json"

            ypa.save_playlist_proposal_incremental(
                {"proposal_id": "pl_1", "channel": "spim", "video_id": "v1"},
                proposals_file=p_pl,
            )
            self.assertEqual(len(json.loads(p_pl.read_text(encoding="utf-8"))), 1)

            dsa.save_drive_proposal_incremental(
                {"proposal_id": "ds_1", "channel": "itphonk", "video_id": "v2"},
                proposals_file=p_ds,
            )
            self.assertEqual(len(json.loads(p_ds.read_text(encoding="utf-8"))), 1)

            ypa.save_playlist_proposal_incremental(
                {"proposal_id": "pl_2", "channel": "spim", "video_id": "v1", "status": "applied"},
                proposals_file=p_pl,
            )
            pl_rows = json.loads(p_pl.read_text(encoding="utf-8"))
            self.assertEqual(len(pl_rows), 1)
            self.assertEqual(pl_rows[0]["status"], "applied")

            dsa.save_drive_proposal_incremental(
                {"proposal_id": "ds_2", "channel": "itphonk", "video_id": "v2", "status": "applied"},
                proposals_file=p_ds,
            )
            ds_rows = json.loads(p_ds.read_text(encoding="utf-8"))
            self.assertEqual(len(ds_rows), 1)
            self.assertEqual(ds_rows[0]["status"], "applied")

    def test_drive_keyboard_does_not_persist_ui_buttons_as_proposals(self):
        with mock.patch.object(
            dsa,
            "save_drive_proposal_incremental",
            side_effect=AssertionError("build_proposal_keyboard must not persist UI state"),
        ):
            kb = dsa.build_proposal_keyboard("p1", ["youtube_short"])
        self.assertEqual(kb["inline_keyboard"][-1][-1]["callback_data"], "drvpub:p1:skip")


if __name__ == "__main__":
    unittest.main()
