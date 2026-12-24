import os
import unittest
from unittest.mock import patch

os.environ["TESTING"] = "1"

import drive_social_audit as dsa


class TestDriveSocialAudit(unittest.TestCase):
    def test_extract_candidates_from_song_folder_and_batch_folder(self):
        song_files = [
            {"Name": "six_seven_funk_short_18s_9x16.mp4", "ID": "v1"},
            {"Name": "six_seven_funk_social_pack.txt", "ID": "t1"},
            {"Name": "youtube_links.txt", "ID": "y1"},
        ]
        cands = dsa.extract_candidates_from_folder(
            "suno_viral_agent",
            "2026-11-28_1937_six_seven_funk",
            song_files,
            read_text_fn=lambda p: "https://youtube.com/shorts/abc" if "youtube_links" in p else "",
        )
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["artist"], "Channel B")
        self.assertTrue(cands[0]["has_existing_yt_short"])

        elig = dsa.check_platform_availability(
            cands[0],
            history={},
            available_buffer_services={"channel_b": {"tiktok", "instagram"}},
            yt_channels_ready={"channel_b"},
        )
        self.assertEqual(elig, ["tiktok", "instagram"])

        batch_files = [
            {"Name": "01_2026-11-21_10000_daura.mp4", "ID": "b1"},
            {"Name": "02_2026-11-22_10_lei.mp4", "ID": "b2"},
            {"Name": "03_2026-11-23_enrico_papi_phonk.mp4", "ID": "b3"},
        ]
        bcands = dsa.extract_candidates_from_folder(
            "Suno_Viral_Agent", "Channel B TikTok lancio 21-11_04-12", batch_files
        )
        self.assertEqual(len(bcands), 3)
        self.assertEqual(bcands[0]["artist"], "Channel B")

    def test_compute_social_slots_returns_both_slots_and_forwards_booked(self):
        schedule_calls = []

        def fake_schedule(**kwargs):
            schedule_calls.append(kwargs)
            if kwargs["platform"] == "instagram":
                return ("2026-11-30T17:00:00Z", "Lun 30/11 18:00 CET")
            return ("2026-12-01T17:00:00Z", "Mar 01/12 18:00 CET")

        booked = ["2026-11-29T10:00:00Z"]
        with patch.object(
            dsa.smart_scheduler, "compute_best_schedule", side_effect=fake_schedule
        ):
            slots = dsa._compute_social_slots("Channel B", booked_datetimes_utc=booked)

        self.assertEqual(
            slots,
            {
                "social_at": "2026-11-30T17:00:00Z",
                "social_label": "Lun 30/11 18:00 CET",
                "yt_at": "2026-12-01T17:00:00Z",
                "yt_label": "Mar 01/12 18:00 CET",
            },
        )
        by_platform = {c["platform"]: c for c in schedule_calls}
        self.assertEqual(set(by_platform), {"instagram", "youtube"})
        self.assertEqual(by_platform["instagram"]["market"], "Italian")
        self.assertEqual(by_platform["instagram"]["artist"], "Channel B")
        self.assertEqual(by_platform["instagram"]["booked_datetimes_utc"], booked)
        self.assertEqual(by_platform["youtube"]["booked_datetimes_utc"], booked)
        self.assertEqual(by_platform["youtube"]["min_gap_hours"], 24.0)

    def test_run_audit_uses_tuple_schedule_and_populates_suggestions(self):
        cand = {
            "id": "ds123",
            "dedup_key": "root/folder/clip",
            "root": "root",
            "folder": "folder",
            "title": "Title",
            "artist": "Channel B",
            "video_name": "clip.mp4",
        }
        schedule_calls = []

        def fake_schedule(**kwargs):
            schedule_calls.append(kwargs)
            if kwargs["platform"] == "instagram":
                return ("2026-11-30T17:00:00Z", "Lun 30/11 18:00 CET")
            return ("2026-12-01T17:00:00Z", "Mar 01/12 18:00 CET")

        with patch.object(dsa, "get_drive_roots", return_value=["root"]), patch.object(
            dsa, "_rclone_lsjson", side_effect=[[{"Name": "folder", "ModTime": "2026-11-28"}], []]
        ), patch.object(
            dsa, "extract_candidates_from_folder", return_value=[cand]
        ), patch.object(
            dsa, "check_platform_availability", return_value=["instagram", "youtube_short"]
        ), patch.object(
            dsa, "_detect_available_buffer_services", return_value={"channel_b": {"instagram"}}
        ), patch.object(
            dsa, "_detect_yt_channels_ready", return_value={"channel_b"}
        ), patch.object(
            dsa, "load_json_safe", return_value={}
        ), patch.object(
            dsa, "atomic_write_json"
        ), patch.object(
            dsa, "save_drive_proposal_incremental"
        ), patch.object(
            dsa, "_send_telegram"
        ), patch.object(
            dsa.smart_scheduler, "compute_best_schedule", side_effect=fake_schedule
        ):
            proposals = dsa.run_audit(max_proposals=1)

        self.assertEqual(len(proposals), 1)
        prop = proposals[0]
        self.assertEqual(prop["suggested_social_at"], "2026-11-30T17:00:00Z")
        self.assertEqual(prop["suggested_social_label"], "Lun 30/11 18:00 CET")
        self.assertEqual(prop["suggested_yt_at"], "2026-12-01T17:00:00Z")
        self.assertEqual(prop["suggested_yt_label"], "Mar 01/12 18:00 CET")
        self.assertEqual({c["platform"] for c in schedule_calls}, {"instagram", "youtube"})
        for call in schedule_calls:
            self.assertEqual(call["booked_datetimes_utc"], [])

if __name__ == "__main__":
    unittest.main()
