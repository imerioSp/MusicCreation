import unittest
from scripts.merge_state_json import (
    merge_drive_social_history,
    merge_drive_social_proposals,
)


class TestDriveSocialHistoryMerge(unittest.TestCase):
    def test_merges_concurrent_platforms_and_proposals_without_conflict(self):
        remote_h = {
            "suno_viral_agent_song_a": {
                "title": "Song A",
                "published": {"tiktok": {"at": "2026-11-29T18:00:00+00:00", "detail": "OK"}},
            }
        }
        local_h = {
            "suno_viral_agent_song_a": {
                "title": "Song A",
                "published": {"instagram": {"at": "2026-11-29T19:00:00+00:00", "detail": "OK"}},
            },
            "suno_viral_agent_song_b": {
                "title": "Song B",
                "published": {"youtube_short": {"at": "2026-11-29T19:05:00+00:00", "detail": "OK"}},
            },
        }
        merged_h = merge_drive_social_history(remote_h, local_h)
        self.assertIn("tiktok", merged_h["suno_viral_agent_song_a"]["published"])
        self.assertIn("instagram", merged_h["suno_viral_agent_song_a"]["published"])
        self.assertIn("suno_viral_agent_song_b", merged_h)

        remote_p = [{"id": "ds1", "dedup_key": "k1", "title": "Song A", "status": "pending"}]
        local_p = [{"id": "ds1", "dedup_key": "k1", "title": "Song A", "status": "applied"}]
        merged_p = merge_drive_social_proposals(remote_p, local_p)
        self.assertEqual(len(merged_p), 1)
        self.assertEqual(merged_p[0]["status"], "applied")


if __name__ == "__main__":
    unittest.main()
