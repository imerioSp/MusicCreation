import unittest
from unittest.mock import patch

import drive_social_apply as dsa
import drive_social_audit as audit


class TestAuditNotionSync(unittest.TestCase):
    @patch(
        "drive_social_audit.notion_client.sync_proposal",
        return_value={"notion_sync_status": "ok", "notion_page_id": "pg-a"},
    )
    def test_new_proposal_gets_notion_metadata(self, mock_sync):
        prop = {"id": "p1", "title": "Titolo", "artist": "Channel B", "status": "pending"}
        out = audit._sync_new_proposal_to_notion(prop)
        mock_sync.assert_called_once()
        self.assertEqual(out["notion_page_id"], "pg-a")
        self.assertEqual(out["notion_sync_status"], "ok")

    @patch("drive_social_audit.notion_client.sync_proposal", return_value={})
    def test_not_configured_leaves_proposal_clean(self, _mock_sync):
        prop = {"id": "p1", "title": "Titolo", "status": "pending"}
        out = audit._sync_new_proposal_to_notion(prop)
        self.assertNotIn("notion_page_id", out)


class TestApplyNotionSync(unittest.TestCase):
    @patch(
        "drive_social_apply.notion_client.sync_proposal",
        return_value={"notion_sync_status": "ok", "notion_page_id": "pg-1"},
    )
    @patch("drive_social_apply.notion_client.apply_editorial_overrides", side_effect=lambda p: p)
    @patch("drive_social_apply._publish_on_buffer", return_value={"instagram": "OK: postato"})
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_publish_updates_notion_metadata(
        self, mock_load, mock_save, _mock_verify, _mock_pub, _mock_edit, mock_sync
    ):
        mock_load.side_effect = [
            [
                {
                    "id": "p1",
                    "dedup_key": "dk1",
                    "title": "Test Video",
                    "artist": "Channel B",
                    "status": "pending",
                    "eligible_platforms": ["instagram"],
                    "video_drive_id": "DRIVEFILE12345",
                }
            ],
            {},
        ]

        res = dsa.apply_proposal("p1", mode="social")

        mock_sync.assert_called_once()
        self.assertEqual(res.get("status"), "applied")
        saved = mock_save.call_args_list[-1].args[1]
        self.assertEqual(saved[0]["notion_page_id"], "pg-1")

    @patch(
        "drive_social_apply.notion_client.sync_proposal",
        return_value={"notion_sync_status": "failed", "notion_sync_error": "HTTP 500"},
    )
    @patch("drive_social_apply.notion_client.apply_editorial_overrides", side_effect=lambda p: p)
    @patch("drive_social_apply._publish_on_buffer", return_value={"instagram": "OK: postato"})
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_notion_failure_does_not_block_publish(
        self, mock_load, _mock_save, _mock_verify, _mock_pub, _mock_edit, _mock_sync
    ):
        mock_load.side_effect = [
            [
                {
                    "id": "p1",
                    "dedup_key": "dk1",
                    "title": "Test Video",
                    "status": "pending",
                    "eligible_platforms": ["instagram"],
                    "video_drive_id": "DRIVEFILE12345",
                }
            ],
            {},
        ]

        res = dsa.apply_proposal("p1", mode="social")

        self.assertEqual(res.get("status"), "applied")

    @patch("drive_social_apply.notion_client.sync_proposal", return_value={})
    @patch(
        "drive_social_apply.notion_client.apply_editorial_overrides",
        side_effect=lambda p: {**p, "title": "Titolo da Notion", "copies": {"yt_title": "YT da Notion"}},
    )
    @patch("drive_social_apply._publish_youtube_full", return_value="OK (https://youtube.com/watch?v=v1)")
    @patch("drive_social_apply._verify_drive_link", return_value=(True, "ok"))
    @patch("drive_social_apply.atomic_write_json")
    @patch("drive_social_apply.load_json_safe")
    def test_editorial_override_used_for_publish(
        self, mock_load, _mock_save, _mock_verify, mock_pub_yt, _mock_edit, _mock_sync
    ):
        mock_load.side_effect = [
            [
                {
                    "id": "p1",
                    "dedup_key": "dk1",
                    "title": "Vecchio",
                    "status": "pending",
                    "eligible_platforms": ["youtube"],
                    "video_drive_id": "DRIVEFILE12345",
                }
            ],
            {},
        ]

        dsa.apply_proposal("p1", mode="youtube")

        published = mock_pub_yt.call_args.args[0]
        self.assertEqual(published["title"], "Titolo da Notion")
        self.assertEqual(published["copies"]["yt_title"], "YT da Notion")


if __name__ == "__main__":
    unittest.main()
