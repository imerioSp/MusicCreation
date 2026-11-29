import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["TESTING"] = "1"

import drive_social_audit as dsa
import notify_buffer as nb


class TestInstagramVideoAudioAndDriveSocial(unittest.TestCase):
    def test_select_confident_instagram_audio_accepts_exact_and_rejects_uncertain(self):
        tracks = [
            {"id": "aud_wrong", "title": "Random Beat", "displayArtist": "Other"},
            {"id": "aud_right", "title": "Six Seven Funk", "displayArtist": "ItPhonk"},
        ]
        best = nb.select_confident_instagram_audio(tracks, "Six Seven Funk", "ItPhonk")
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "aud_right")

        # Se artista in conflitto o titolo troppo distante, deve restituire None
        ambiguous = [
            {"id": "aud_1", "title": "Six Seven", "displayArtist": "Unknown DJ"},
            {"id": "aud_2", "title": "Six Seven Remix", "displayArtist": "Another Artist"},
        ]
        self.assertIsNone(nb.select_confident_instagram_audio(ambiguous, "Six Seven Funk", "ItPhonk"))

    @patch("notify_buffer.buffer_graphql")
    def test_instagram_reel_with_audio_falls_back_cleanly_if_audio_field_rejected(self, mock_gql):
        mock_gql.side_effect = [
            ValueError("Unknown field audio on InstagramPostMetadataInput"),
            {"createPost": {"post": {"id": "ig_reel_ok", "status": "scheduled"}}},
        ]
        res = nb.create_buffer_post(
            "ch_ig",
            "instagram",
            "Caption #italianphonk",
            video_url="https://example.com/reel.mp4",
            audio_id="meta_audio_123",
        )
        self.assertEqual(res["post"]["id"], "ig_reel_ok")
        first_meta = mock_gql.call_args_list[0].args[1]["input"]["metadata"]["instagram"]
        second_meta = mock_gql.call_args_list[1].args[1]["input"]["metadata"]["instagram"]
        self.assertEqual(first_meta["type"], "reel")
        self.assertEqual(first_meta["audio"]["audioId"], "meta_audio_123")
        self.assertNotIn("audio", second_meta)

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
        self.assertEqual(cands[0]["artist"], "ItPhonk")
        self.assertTrue(cands[0]["has_existing_yt_short"])

        elig = dsa.check_platform_availability(
            cands[0],
            history={},
            available_buffer_services={"itphonk": {"tiktok", "instagram"}},
            yt_channels_ready={"itphonk"},
        )
        self.assertEqual(elig, ["tiktok", "instagram"])

        batch_files = [
            {"Name": "01_2026-11-21_10000_daura.mp4", "ID": "b1"},
            {"Name": "02_2026-11-22_10_lei.mp4", "ID": "b2"},
            {"Name": "03_2026-11-23_enrico_papi_phonk.mp4", "ID": "b3"},
        ]
        bcands = dsa.extract_candidates_from_folder(
            "Suno_Viral_Agent", "ItPhonk TikTok lancio 21-11_04-12", batch_files
        )
        self.assertEqual(len(bcands), 3)
        self.assertEqual(bcands[0]["artist"], "ItPhonk")

    def test_extra_commands_dispatch_drivesocial_and_ytschedule_force(self):
        from vercel_bot.api import extra_commands as ec

        sent = []
        ctx = {
            "owner": "imerioSp",
            "repo": "MusicCreation",
            "gh_headers": {},
            "tg_post": lambda m, p: sent.append((m, p)),
            "trigger_music_workflow": MagicMock(),
            "trigger_grok_translation": MagicMock(),
        }
        with patch.object(ec, "_gh_dispatch", return_value=(True, 204)) as m_disp:
            self.assertTrue(ec.handle_extra_command("/drivesocial", 123, ctx))
            m_disp.assert_called_with("imerioSp", "MusicCreation", "drive_social_audit.yml", {})

            self.assertTrue(ec.handle_extra_command("/ytschedule force", 123, ctx))
            m_disp.assert_called_with(
                "imerioSp",
                "MusicCreation",
                "yt_schedule_audit.yml",
                {},
                inputs={"notify_if_empty": "true", "force_schedule": "true"},
            )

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
            slots = dsa._compute_social_slots("ItPhonk", booked_datetimes_utc=booked)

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
        self.assertEqual(by_platform["instagram"]["artist"], "ItPhonk")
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
            "artist": "ItPhonk",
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
            dsa, "_detect_available_buffer_services", return_value={"itphonk": {"instagram"}}
        ), patch.object(
            dsa, "_detect_yt_channels_ready", return_value={"itphonk"}
        ), patch.object(
            dsa, "load_json_safe", return_value={}
        ), patch.object(
            dsa, "atomic_write_json"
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

    def test_new_workflows_have_concurrency(self):
        for name in ("drive_social_audit.yml", "apply_drive_social.yml"):
            txt = (Path(".github/workflows") / name).read_text(encoding="utf-8")
            self.assertIn("concurrency:", txt)


if __name__ == "__main__":
    unittest.main()
