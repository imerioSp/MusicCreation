import unittest

from tests.support._test_env import install_test_env
install_test_env()

import distrokid_releases as dr


class TestDistrokidP2(unittest.TestCase):
    def test_long_titles_same_prefix_do_not_collide(self):
        a = "A" * 80 + " ALPHA"
        b = "A" * 80 + " BETA"
        k1 = dr.make_release_key("spim ai project", a)
        k2 = dr.make_release_key("spim ai project", b)
        self.assertNotEqual(k1, k2)
        self.assertTrue(k1.startswith("spim::"))
        self.assertTrue(k2.startswith("spim::"))

    def test_migration_keeps_steps_and_detected_at(self):
        # Fixture locale: la migrazione non deve dipendere dal contenuto reale di
        # distrokid_processed.json (cresce nel tempo e rende il test fragile).
        flat = {
            "spotify:album:AAAA1111": {
                "title": "Alpha", "artist": "spim ai project",
                "spotify_url": "https://open.spotify.com/album/AAAA1111",
                "steps": {"launched": True}, "detected_at": 100,
            },
            "spim::beta::0123456789": {
                "title": "Beta", "artist": "spim ai project",
                "steps": {"promo_sent": True}, "detected_at": 200,
            },
            "https://open.spotify.com/track/CCCC2222": {
                "title": "Gamma", "artist": "spim ai project",
                "spotify_url": "https://open.spotify.com/track/CCCC2222",
                "steps": ["detected"], "detected_at": 300,
            },
        }
        old = {k: dict(v) for k, v in flat.items()}
        state = {k: dict(v) for k, v in flat.items()}
        report = dr.migrate_distrokid_state(state, dry_run=False)
        self.assertEqual(report["input_records"], len(flat))
        self.assertEqual(report["output_records"], len(flat))
        self.assertEqual(report["merged"], 0)
        releases = state["releases"]
        # steps and detected_at preserved for each original record (matched by spotify_url or title)
        for old_k, old_rec in old.items():
            found = None
            for rec in releases.values():
                if old_rec.get("spotify_url") and rec.get("spotify_url") == old_rec.get("spotify_url"):
                    found = rec
                    break
                if rec.get("title") == old_rec.get("title"):
                    found = rec
                    break
            self.assertIsNotNone(found, old_k)
            self.assertEqual(found.get("steps"), old_rec.get("steps"))
            self.assertEqual(found.get("detected_at"), old_rec.get("detected_at"))

    def test_promo_card_picks_correct_candidate(self):
        promo_cards = [
            {"account": "a", "message_id": "m1", "subject": "Promo", "filename": "WrongSong.jpg", "decoded_filename": "WrongSong.jpg", "attachment_id": "1", "internal_ts": 100},
            {"account": "a", "message_id": "m2", "subject": "Promo My Song", "filename": "MySong.jpg", "decoded_filename": "MySong.jpg", "attachment_id": "2", "internal_ts": 100},
        ]
        got = dr._match_promo_card("My Song", promo_cards, used_card_ids=set(), release_detected_at=120)
        self.assertIsNotNone(got)
        self.assertEqual(got["promo_card_id"], "m2:2")

    def test_ambiguous_promo_card_not_associated(self):
        promo_cards = [
            {"account": "a", "message_id": "m1", "subject": "My Song remix", "filename": "MySongRemix.jpg", "decoded_filename": "MySongRemix.jpg", "attachment_id": "1"},
            {"account": "a", "message_id": "m2", "subject": "My Song live", "filename": "MySongLive.jpg", "decoded_filename": "MySongLive.jpg", "attachment_id": "2"},
        ]
        # both contain "my song" similarly -> ambiguous
        got = dr._match_promo_card("My Song", promo_cards, used_card_ids=set())
        self.assertIsNone(got)

    def test_used_promo_card_not_reassociated(self):
        promo_cards = [
            {"account": "a", "message_id": "m2", "subject": "Promo My Song", "filename": "MySong.jpg", "decoded_filename": "MySong.jpg", "attachment_id": "2"},
        ]
        got = dr._match_promo_card("My Song", promo_cards, used_card_ids={"m2:2"})
        self.assertIsNone(got)

    def test_title_variant_does_not_reset_steps(self):
        dk_state = {"releases": {}, "aliases": {}}
        rel1 = {"artist":"spim ai project","title":"My Great Song","spotify_url":"https://open.spotify.com/album/ABC123","stores":["spotify"],"track_count":1,"promo_card":None}
        entry, _ = dr.merge_release_into_state(dk_state, rel1, set())
        entry["steps"]["youtube_synced"] = True
        entry["steps"]["buffer_instagram"] = True
        # same release, slightly different title variant
        rel2 = {"artist":"spim ai project","title":"My Great Song (Radio Edit)","spotify_url":"https://open.spotify.com/album/ABC123","stores":["spotify","tiktok"],"track_count":1,"promo_card":None}
        entry2, _ = dr.merge_release_into_state(dk_state, rel2, set())
        self.assertTrue(entry2["steps"]["youtube_synced"])
        self.assertTrue(entry2["steps"]["buffer_instagram"])
        # only one record for same spotify id
        self.assertEqual(len(dk_state["releases"]), 1)

    def test_release_without_spotify(self):
        dk_state = {"releases": {}, "aliases": {}}
        rel = {"artist":"ItPhonk","title":"No Spotify Yet","spotify_url":"","stores":["apple_music"],"track_count":1,"promo_card":None}
        entry, changed = dr.merge_release_into_state(dk_state, rel, set())
        self.assertTrue(changed)
        self.assertEqual(entry.get("spotify_url"), "")
        self.assertIn("itphonk::", entry["release_key"])

    def test_e2e_gmail_digest_no_double_buffer_post(self):
        # simulate: first run posts, second run should not repost (idempotent)
        import gmail_digest as gd
        # build minimal fake emails
        emails = [{
            "account": "spimaiproject@gmail.com",
            "from": "DistroKid <noreply@distrokid.com>",
            "subject": 'Your music "Test Song" is live',
            "full_text": "Artist: spim ai project\nTitolo: Test Song\nhttps://open.spotify.com/album/XYZ999\nNumero di brani: 1",
            "message_id": "msg1",
            "attachments": [],
        }]
        dk_state = {"releases": {}, "aliases": {}}
        pending = []
        releases = dr.aggregate_distrokid_releases(emails)
        self.assertEqual(len(releases), 1)
        rel = releases[0]
        # first merge
        entry, _ = dr.merge_release_into_state(dk_state, rel, set())
        entry["steps"]["buffer_instagram"] = True
        entry["steps"]["buffer_threads"] = True
        entry["steps"]["youtube_synced"] = True
        entry["steps"]["curators_proposed"] = True
        # second merge same release - should not reset
        entry2, _ = dr.merge_release_into_state(dk_state, rel, set())
        self.assertTrue(entry2["steps"]["buffer_instagram"])
        self.assertTrue(entry2["steps"]["buffer_threads"])
        # no duplicate record
        self.assertEqual(len(dk_state["releases"]), 1)


if __name__ == "__main__":
    unittest.main()
