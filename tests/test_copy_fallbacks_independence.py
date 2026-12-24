"""
Regression guard per la decisione A: i copy di fallback/rilancio restano
definiti localmente in ciascun modulo, senza un registry condiviso e senza
accoppiamento diretto tra l'audit Drive e la pipeline Buffer.
"""
import inspect
import unittest

import buffer_spotify_relaunch as bsr
import drive_social_audit as dsa


class TestCopyFallbacksRemainIndependent(unittest.TestCase):
    def test_no_direct_coupling_between_audit_and_relaunch(self):
        self.assertNotIn("import buffer_spotify_relaunch", inspect.getsource(dsa))
        self.assertNotIn("import drive_social_audit", inspect.getsource(bsr))
        self.assertFalse(hasattr(dsa, "build_relaunch_copies"))
        self.assertFalse(hasattr(dsa, "build_content_waterfall_copies"))
        self.assertFalse(hasattr(bsr, "_parse_captions_from_pack"))

    def test_audit_fallback_channel_a_is_platform_native(self):
        caps = dsa._parse_captions_from_pack("", "Chicken Potato", "Channel A")
        self.assertNotEqual(caps["tiktok"], caps["instagram"])
        self.assertIn("/go/channel_a", caps["instagram"].lower())
        self.assertNotIn("http", caps["tiktok"].lower())
        self.assertIn("chicken potato", caps["yt_description"].lower())

    def test_relaunch_copies_keep_own_shape_without_audit_fields(self):
        copies = bsr.build_relaunch_copies(
            {"artist": "Channel A", "title": "Chicken Potato", "spotify_url": "https://open.spotify.com/album/X"},
            smart_link_base="https://app.example.com",
        )
        self.assertEqual(set(copies), {"tiktok", "instagram", "threads"})
        self.assertIn("/go/channel_a", copies["instagram"].lower())
        self.assertNotEqual(copies["tiktok"], copies["instagram"])
        self.assertNotIn("http", copies["tiktok"].lower())

    def test_fallbacks_stay_distinct_for_same_track_and_artist(self):
        rel = {"artist": "Channel B", "title": "Tiki Taka", "spotify_url": "https://open.spotify.com/album/Y"}
        relaunch = bsr.build_relaunch_copies(rel)
        audit = dsa._parse_captions_from_pack("", "Tiki Taka", "Channel B")
        self.assertNotEqual(relaunch["tiktok"], audit["tiktok"])
        self.assertNotEqual(relaunch["instagram"], audit["instagram"])


if __name__ == "__main__":
    unittest.main()
