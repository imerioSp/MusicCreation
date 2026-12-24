from pathlib import Path
import os
import unittest
from unittest.mock import MagicMock, patch

import yt_monetization as ytm


class TestYtMonetization(unittest.TestCase):
    def test_standard_ypp_channel_clears_paid_placement_and_returns_studio_url(self):
        mock_yt = MagicMock()
        with patch.dict(os.environ, {"YT_CONTENT_OWNER_ID": "", "YT_MONETIZATION_POLICY_ID": ""}, clear=False):
            res = ytm.ensure_video_monetization(mock_yt, "vid_123", title="Tiki Taka", channel_key="channel_b")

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
            {"YT_CONTENT_OWNER_ID_CHANNEL_B": "OWNER_1", "YT_MONETIZATION_POLICY_ID_CHANNEL_B": "POL_MONETIZE"},
            clear=False,
        ):
            res = ytm.ensure_video_monetization(
                mock_yt,
                "vid_999",
                title="Enrico Papi Funk",
                channel_key="channel_b",
                partner_service=mock_partner,
            )

        self.assertTrue(res["enabled"])
        self.assertEqual(res["mode"], "partner_api")
        self.assertIn("ASSET_99", res["detail"])
        mock_partner.ownership().update.assert_called_once()
        mock_partner.claims().insert.assert_called_once()


    def test_extract_ids_and_build_run_agent_markup_with_monetization_buttons(self):
        import json
        links_txt = (
            "📺 Video (Channel B): https://youtu.be/abc123XYZ\n"
            "📱 Short (Channel B): https://youtube.com/shorts/def456UVW\n"
        )
        ids = ytm.extract_youtube_video_ids_from_text(links_txt)
        self.assertEqual(ids, ["abc123XYZ", "def456UVW"])

        text = ytm.format_studio_monetization_links_text(ids)
        self.assertIn("https://studio.youtube.com/video/abc123XYZ/monetization", text)
        self.assertIn("https://studio.youtube.com/video/def456UVW/monetization", text)

        markup = json.loads(ytm.build_run_agent_reply_markup("idea_42", ids, include_launch_all=True))
        mon_row = markup["inline_keyboard"][-1]
        self.assertEqual(mon_row[0]["text"], "💰 Monetizza Video")
        self.assertEqual(mon_row[0]["url"], "https://studio.youtube.com/video/abc123XYZ/monetization")
        self.assertEqual(mon_row[1]["text"], "💰 Monetizza Short")
        self.assertEqual(mon_row[1]["url"], "https://studio.youtube.com/video/def456UVW/monetization")

    def test_yt_catalog_apply_includes_studio_monetization_link_in_telegram_summary(self):
        import tempfile
        import yt_catalog_apply as yca

        with tempfile.TemporaryDirectory() as tmpdir:
            prop_path = Path(tmpdir) / "proposals.json"
            hist_path = Path(tmpdir) / "history.json"
            prop_path.write_text(
                '[{"id":"p1","batch_id":"b1","channel":"channel_b","video_id":"vid777","status":"approved_all","current":{"views":10,"views_per_day":1.0},"proposed":{}}]',
                encoding="utf-8",
            )
            hist_path.write_text("[]", encoding="utf-8")

            with patch.object(yca, "PROPOSALS_FILE", str(prop_path)),                  patch.object(yca, "HISTORY_FILE", str(hist_path)),                  patch.object(yca, "TARGET_ID", "p1"),                  patch.object(yca, "APPLY_MODE", "all"),                  patch.object(yca, "TELEGRAM_TOKEN", "tok"),                  patch.object(yca, "TELEGRAM_CHAT_ID", "123"),                  patch("yt_catalog_apply.apply_single", return_value=["SEO+Config"]),                  patch("yt_catalog_apply.tg_post_safe") as mock_tg:
                yca.main()

            sent_text = mock_tg.call_args.kwargs["payload"]["text"]
            self.assertIn("https://studio.youtube.com/video/vid777/monetization", sent_text)
            self.assertIn("Attiva monetizzazione", sent_text)


if __name__ == "__main__":
    unittest.main()
