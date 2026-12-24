import unittest

import distrokid_releases as dr


class TestDistroKidReleases(unittest.TestCase):
    def test_aggregates_multi_store_multi_track_and_promo_card(self):
        emails = [
            {
                "account": "account1@example.com",
                "message_id": "m_amz",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Sei online! "Tiki Taka" è su Amazon',
                "body": "Artista: Channel B\nTitolo dell'album: Tiki Taka\nNumero di brani: 4\nAmazon Music attivo.",
                "attachments": [],
            },
            {
                "account": "account1@example.com",
                "message_id": "m_spot",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Sei online! "Tiki Taka" è su Spotify',
                "body": "Artista: Channel B\nTitolo dell'album: Tiki Taka\nNumero di brani: 4\nhttps://open.spotify.com/intl-it/album/1cmEUAJJ5hXDFWGVifTzbu",
                "attachments": [],
            },
            {
                "account": "account1@example.com",
                "message_id": "m_card",
                "from": "DistroKid <mailbot@distrokid.com>",
                "subject": 'Here is "Tiki Taka" promo card',
                "body": "Promo card",
                "attachments": [{"filename": "distrokid_promocard_Tiki_Taka.jpg", "attachment_id": "att_1"}],
            },
        ]
        releases = dr.aggregate_distrokid_releases(emails)
        self.assertEqual(len(releases), 1)
        rel = releases[0]
        self.assertEqual(rel["release_key"], "spotify:album:1cmEUAJJ5hXDFWGVifTzbu")
        self.assertEqual(rel["track_count"], 4)
        self.assertTrue(rel["is_multi_track"])
        self.assertEqual(rel["spotify_url"], "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu")
        self.assertIn("amazon", rel["stores"])
        self.assertIn("spotify", rel["stores"])
        self.assertIsNotNone(rel["promo_card"])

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

    def test_short_title_does_not_false_match_promo_card(self):
        promo_cards = [{
            "account": "account1@example.com",
            "message_id": "m_card",
            "subject": "Here is Oxygen Track promo card",
            "filename": "oxygen_track.jpg",
            "decoded_filename": "oxygen_track.jpg",
            "attachment_id": "att_x",
        }]
        self.assertIsNone(dr._match_promo_card("Oxy", promo_cards))
        exact = [{
            "account": "account1@example.com",
            "message_id": "m_exact",
            "subject": "Oxy",
            "filename": "oxy.jpg",
            "decoded_filename": "oxy.jpg",
            "attachment_id": "att_y",
        }]
        self.assertEqual(dr._match_promo_card("Oxy", exact)["attachment_id"], "att_y")

    def test_short_title_matches_real_promo_card_format(self):
        promo_cards = [{
            "account": "account1@example.com",
            "message_id": "m_real",
            "subject": 'Here is "Oxy" promo card',
            "filename": "distrokid_promocard_Oxy.jpg",
            "decoded_filename": "distrokid_promocard_Oxy.jpg",
            "attachment_id": "att_z",
        }]
        self.assertEqual(dr._match_promo_card("Oxy", promo_cards)["attachment_id"], "att_z")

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
