import unittest
from unittest.mock import patch

from tests.support._test_env import install_test_env
install_test_env()

import drive_social_apply as dsa


class TestP1Regressions(unittest.TestCase):
    def test_partial_application_keeps_retryable_status(self):
        proposals = [{
            "id": "p1", "dedup_key": "k1", "title": "t", "artist": "a",
            "status": "pending", "eligible_platforms": ["youtube","youtube_short"],
            "drive_direct_url": "https://drive.google.com/file/d/P1FILE12345/view",
        }]
        history = {}
        with patch.object(dsa, "load_json_safe", side_effect=[proposals, history, proposals]):
            with patch.object(dsa, "atomic_write_json", return_value=None):
                with patch.object(dsa, "_verify_drive_link", return_value=(True, "HTTP 200")):
                    with patch.object(dsa, "_publish_youtube_full", return_value="OK (https://youtube.com/watch?v=1 2026-01-01)"):
                        with patch.object(dsa, "_publish_youtube_short", side_effect=RuntimeError("boom")):
                            with patch.object(dsa, "send_telegram_resilient", return_value=None):
                                res = dsa.apply_proposal("p1", mode="all")
        self.assertEqual(res["status"], "partial")
        self.assertTrue(str(res["outcomes"]["youtube"]).startswith("OK"))
        self.assertIn("errore", str(res["outcomes"]["youtube_short"]))


if __name__ == "__main__":
    unittest.main()
