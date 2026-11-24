import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import yt_playlist_audit as ypa
import yt_playlist_apply as ypap


class TestYtPlaylistAudit(unittest.TestCase):
    def test_sanitize_and_cap_plan_filters_invalid_dedups_and_finds_duplicates(self):
        videos = [
            {"video_id": "v1", "title": "Song 1", "views": 100},
            {"video_id": "v2", "title": "Song 2", "views": 200},
            {"video_id": "v3", "title": "Song 3", "views": 300},
        ]
        playlists = [
            {
                "playlist_id": "PL1",
                "title": "Italian Phonk",
                "items": [
                    {"playlist_item_id": "item_1", "video_id": "v1", "title": "Song 1", "privacy": "public"},
                    {"playlist_item_id": "item_dup", "video_id": "v1", "title": "Song 1", "privacy": "public"},
                ],
            }
        ]
        raw_plan = ypa.PlaylistAuditPlan(
            rationale="Sistema duplicati e aggiunge tracce mancanti.",
            new_playlists=[
                ypa.NewPlaylistItem(title="New Drift Mix", description="Top drift", video_ids=["v2", "v3", "INVALID"]),
            ],
            add_to_existing=[
                ypa.ExistingPlaylistAdd(playlist_id="PL1", video_ids=["v1", "v2", "NON_EXISTENT"]),
            ],
            remove_from_existing=[],
        )

        clean = ypa.sanitize_and_cap_plan(raw_plan, videos, playlists, max_ops=20)
        # 1 duplicato rimosso + 1 video aggiunto (v2, v1 skippato) + 1 nuova playlist + 2 video (v2, v3) = 5 ops
        self.assertEqual(len(clean["remove_from_existing"]), 1)
        self.assertEqual(clean["remove_from_existing"][0]["playlist_item_id"], "item_dup")
        self.assertEqual(clean["add_to_existing"][0]["video_ids"], ["v2"])
        self.assertEqual(clean["new_playlists"][0]["video_ids"], ["v2", "v3"])
        self.assertEqual(clean["total_ops"], 5)

    @patch("yt_playlist_apply.yac.get_youtube_service")
    def test_apply_playlist_proposal_executes_create_add_remove(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.playlists().insert().execute.return_value = {"id": "PL_NEW"}
        mock_get_yt.return_value = mock_yt

        proposal = {
            "id": "pl_1_itphonk",
            "channel": "itphonk",
            "plan": {
                "new_playlists": [{"title": "Drift", "description": "Desc", "video_ids": ["v1", "v2"]}],
                "add_to_existing": [{"playlist_id": "PL1", "playlist_title": "Main", "video_ids": ["v3"]}],
                "remove_from_existing": [{"playlist_id": "PL1", "playlist_item_id": "item_dup", "video_id": "v1"}],
            },
        }
        res = ypap.apply_playlist_proposal(proposal)
        self.assertEqual(len(res["created_links"]), 1)
        self.assertEqual(res["added_count"], 3)
        self.assertEqual(res["removed_count"], 1)
        self.assertEqual(res["errors"], [])


if __name__ == "__main__":
    unittest.main()
