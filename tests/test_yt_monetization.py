import os
import unittest
from unittest.mock import MagicMock, patch

import yt_monetization as ytm


class TestYtMonetization(unittest.TestCase):
    def test_standard_ypp_channel_clears_paid_placement_and_returns_studio_url(self):
        mock_yt = MagicMock()
        with patch.dict(os.environ, {"YT_CONTENT_OWNER_ID": "", "YT_MONETIZATION_POLICY_ID": ""}, clear=False):
            res = ytm.ensure_video_monetization(mock_yt, "vid_123", title="Tiki Taka", channel_key="itphonk")

        self.assertFalse(res["enabled"])
        self.assertEqual(res["mode"], "studio_manual")
        self.assertTrue(res["paid_placement_cleared"])
        self.assertEqual(res["studio_url"], "https://studio.youtube.com/video/vid_123/monetization")
        mock_yt.videos().update.assert_called_once_with(
            part="paidProductPlacementDetails",
            body={"id": "vid_123", "paidProductPlacementDetails": {"hasPaidProductPlacement": False}},
        )

    def test_cms_partner_channel_enables_monetization_via_partner_api(self):
        mock_yt = MagicMock()
        mock_partner = MagicMock()
        mock_partner.assets().insert().execute.return_value = {"id": "ASSET_99"}

        with patch.dict(
            os.environ,
            {"YT_CONTENT_OWNER_ID_ITPHONK": "OWNER_1", "YT_MONETIZATION_POLICY_ID_ITPHONK": "POL_MONETIZE"},
            clear=False,
        ):
            res = ytm.ensure_video_monetization(
                mock_yt,
                "vid_999",
                title="Enrico Papi Funk",
                channel_key="itphonk",
                partner_service=mock_partner,
            )

        self.assertTrue(res["enabled"])
        self.assertEqual(res["mode"], "partner_api")
        self.assertIn("ASSET_99", res["detail"])
        mock_partner.ownership().update.assert_called_once()
        mock_partner.claims().insert.assert_called_once()


if __name__ == "__main__":
    unittest.main()
