import unittest

import distrokid_releases as dr


class TestDistroKidReleases(unittest.TestCase):
    def test_late_promo_card_recovers_only_missing_instagram_step(self):
        state = {}
        rel_day1 = {
            "release_key": "channel_a::meme_fever",
            "artist": "Channel A",
            "title": "Meme Fever",
            "track_count": 3,
            "spotify_url": "https://open.spotify.com/album/NEW123",
            "stores": ["spotify"],
            "promo_card": None,
        }
        entry1, changed1 = dr.merge_release_into_state(state, rel_day1)
        self.assertTrue(changed1)
        entry1["steps"]["buffer_threads"] = True  # Threads pubblicato, Instagram saltato per assenza card

        # Giorno dopo arriva la Promo Card
        rel_day2 = dict(rel_day1, promo_card={"filename": "meme_fever.jpg", "message_id": "m2", "attachment_id": "a2"})
        entry2, changed2 = dr.merge_release_into_state(state, rel_day2)
        self.assertTrue(changed2)
        self.assertIsNotNone(entry2["promo_card"])
        self.assertTrue(entry2["steps"]["buffer_threads"])
        self.assertFalse(entry2["steps"]["buffer_instagram"])

    def test_migrates_legacy_url_keyed_state(self):
        legacy_url = "https://open.spotify.com/album/OLD999"
        state = {
            legacy_url: {
                "title": "Old Track",
                "artist": "Channel B",
                "youtube_synced": True,
                "buffer_relaunched": True,
                "curators_proposed": True,
            }
        }
        rel = {
            "release_key": "channel_b::old_track",
            "artist": "Channel B",
            "title": "Old Track",
            "track_count": 1,
            "spotify_url": legacy_url,
            "stores": ["spotify"],
            "promo_card": None,
        }
        entry, changed = dr.merge_release_into_state(state, rel)
        self.assertTrue(changed)
        self.assertNotIn(legacy_url, state)
        self.assertTrue(entry["steps"]["youtube_synced"])
        self.assertTrue(entry["steps"]["buffer_instagram"])
        self.assertTrue(entry["steps"]["buffer_threads"])
        self.assertTrue(entry["steps"]["curators_proposed"])


if __name__ == "__main__":
    unittest.main()
