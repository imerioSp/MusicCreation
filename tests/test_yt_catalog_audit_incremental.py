import json
import os

os.environ["TESTING"] = "1"
import tempfile
import unittest
from pathlib import Path

import yt_catalog_audit as yca


class TestYtCatalogAuditIncremental(unittest.TestCase):
    def test_save_proposal_incremental_persists_immediately_and_updates_by_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_file = Path(tmp) / "yt_audit_proposals.json"

            p1 = {
                "proposal_id": "prop_1",
                "channel": "spim",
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

            # Seconda proposta salvata prima che finisca il ciclo
            p2 = {
                "proposal_id": "prop_2",
                "channel": "itphonk",
                "video_id": "vid_202",
                "mode": "cannibalization",
                "status": "pending",
            }
            yca.save_proposal_incremental(p2, proposals_file=p_file)
            rows_after_2 = json.loads(p_file.read_text(encoding="utf-8"))
            self.assertEqual(len(rows_after_2), 2)

            # Aggiornamento sullo stesso proposal_id (es. dopo invio Telegram) non duplica
            p1_updated = {
                "proposal_id": "prop_1",
                "channel": "spim",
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


if __name__ == "__main__":
    unittest.main()
