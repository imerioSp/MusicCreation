import json
import unittest
from unittest.mock import Mock, patch

import notify_buffer as nb


class TestNotifyBuffer(unittest.TestCase):
    def test_find_drive_file_prefers_short_18s(self):
        files = [
            {"Name": "song_tiktok_9x16.mp4", "ID": "ID_FULL"},
            {"Name": "song_short_18s_9x16.mp4", "ID": "ID_SHORT"},
            {"Name": "song_cover.jpg", "ID": "ID_COVER"},
        ]
        vid = nb.find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4",))
        cov = nb.find_drive_file(files, ("cover",), (".jpg",))
        self.assertEqual(vid["ID"], "ID_SHORT")
        self.assertEqual(cov["ID"], "ID_COVER")

    def test_find_drive_file_skips_malformed_entries(self):
        files = [
            {"Name": None, "ID": "bad_1"},
            {"ID": "bad_2"},
            {"Name": "", "ID": "bad_3"},
            {"Name": "song_cover.jpg", "ID": "ID_COVER"},
        ]
        cov = nb.find_drive_file(files, ("cover",), (".jpg",))
        self.assertEqual(cov["ID"], "ID_COVER")
        self.assertIsNone(nb.find_drive_file(files, ("missing",), (".mp4",)))

    @patch("notify_buffer.subprocess.run")
    def test_drive_direct_url_requires_name_and_id(self, mock_run):
        self.assertEqual(nb.drive_direct_url("folder", {"ID": "x"}), "")
        self.assertEqual(nb.drive_direct_url("folder", {"Name": "x.mp4"}), "")
        self.assertEqual(nb.drive_direct_url("folder", None), "")
        url = nb.drive_direct_url("folder", {"Name": "x.mp4", "ID": "abc"})
        self.assertEqual(url, "https://drive.google.com/uc?export=download&id=abc")
        mock_run.assert_called_once()

    def test_sanitize_social_copy_enforces_platform_seo_rules(self):
        raw = "Chicken Potato Eurodance drop! #fyp #viral #eurodance #chickenpotato #aimusic #dance #meme #extra"
        tt = nb.sanitize_social_copy(raw, "tiktok")
        self.assertNotIn("#fyp", tt.lower())
        self.assertNotIn("#viral", tt.lower())
        self.assertEqual(tt.count("#"), 5)

        th = nb.sanitize_social_copy(raw, "threads", yt_url="https://youtu.be/abc123")
        self.assertEqual(th.count("#"), 1)
        self.assertIn("https://youtu.be/abc123", th)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_never_exceeds_platform_limit(self):
        long_url = "https://youtu.be/" + ("a" * 600)
        th = nb.sanitize_social_copy("Testo molto lungo " * 100, "threads", yt_url=long_url)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_drops_body_when_footer_fills_budget(self):
        prefix = "▶️ "
        url = "https://youtu.be/" + ("a" * (489 - len(prefix) - len("https://youtu.be/")))
        footer = f"{prefix}{url}"
        self.assertEqual(len(footer), 489)
        th = nb.sanitize_social_copy("Testo molto lungo " * 100, "threads", yt_url=url)
        self.assertEqual(th, footer)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_protects_link_already_in_body(self):
        url = "https://youtu.be/abc123"
        raw = ("parola " * 120) + f"Guarda qui {url} #musica"
        th = nb.sanitize_social_copy(raw, "threads", yt_url=url)
        self.assertIn(url, th)
        self.assertEqual(th.count(url), 1)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_does_not_corrupt_longer_url(self):
        url = "https://youtu.be/abc"
        longer = "https://youtu.be/abc123"
        th = nb.sanitize_social_copy(f"Guarda {longer} e anche {url}", "threads", yt_url=url)
        self.assertIn(longer, th)
        self.assertEqual(th.count(longer), 1)
        self.assertIn(f"▶️ {url}", th)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_avoids_duplicate_link_arrow(self):
        url = "https://youtu.be/abc123"
        th = nb.sanitize_social_copy(f"Guarda ▶️ {url} ora", "threads", yt_url=url)
        self.assertEqual(th.count("▶️"), 1)
        self.assertEqual(th.count(url), 1)
        self.assertLessEqual(len(th), 490)

    def test_truncate_body_respects_budget_boundaries(self):
        self.assertEqual(nb._truncate_body("contenuto", 0), "")
        self.assertEqual(nb._truncate_body("contenuto", -3), "")
        self.assertEqual(nb._truncate_body("contenuto", 1), "…")
        self.assertEqual(nb._truncate_body("ciao", 10), "ciao")
        self.assertLessEqual(len(nb._truncate_body("parola lunga qui", 6)), 6)

    def test_sanitize_social_copy_truncates_body_at_word_boundary(self):
        raw = ("x" * 480) + " " + ("y" * 100) + " #tag"
        th = nb.sanitize_social_copy(raw, "threads")
        self.assertTrue(th.startswith(("x" * 480) + "…"))
        self.assertNotIn("y", th)
        self.assertLessEqual(len(th), 490)

    def test_sanitize_social_copy_prioritizes_link_over_hashtags_when_footer_too_long(self):
        url = "https://youtu.be/" + ("a" * 283)
        raw = "Testo molto lungo " * 100 + " #" + ("b" * 200)
        th = nb.sanitize_social_copy(raw, "threads", yt_url=url)
        self.assertIn(url, th)
        self.assertEqual(th.count("#"), 1)
        self.assertLessEqual(len(th), 490)

    @patch("notify_buffer.buffer_graphql")
    def test_create_buffer_post_formats_instagram_reel(self, mock_gql):
        mock_gql.return_value = {"createPost": {"post": {"id": "post_1", "status": "scheduled"}}}
        res = nb.create_buffer_post("ch_ig", "instagram", "Test caption", video_url="https://example.com/v.mp4")
        self.assertEqual(res["post"]["id"], "post_1")
        variables = mock_gql.call_args.args[1]["input"]
        self.assertEqual(variables["metadata"]["instagram"]["type"], "reel")
        self.assertEqual(variables["assets"], [{"video": {"url": "https://example.com/v.mp4"}}])

    def test_select_confident_instagram_audio_accepts_exact_and_rejects_uncertain(self):
        tracks = [
            {"id": "aud_wrong", "title": "Random Beat", "displayArtist": "Other"},
            {"id": "aud_right", "title": "Six Seven Funk", "displayArtist": "Channel B"},
        ]
        best = nb.select_confident_instagram_audio(tracks, "Six Seven Funk", "Channel B")
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "aud_right")

        # Se artista in conflitto o titolo troppo distante, deve restituire None
        ambiguous = [
            {"id": "aud_1", "title": "Six Seven", "displayArtist": "Unknown DJ"},
            {"id": "aud_2", "title": "Six Seven Remix", "displayArtist": "Another Artist"},
        ]
        self.assertIsNone(nb.select_confident_instagram_audio(ambiguous, "Six Seven Funk", "Channel B"))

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

    @patch("notify_buffer.time.sleep")
    @patch("notify_buffer.requests.post")
    def test_buffer_graphql_retries_on_non_json_response(self, mock_post, mock_sleep):
        bad = Mock()
        bad.raise_for_status = Mock()
        bad.json = Mock(side_effect=json.JSONDecodeError("bad", "", 0))
        good = Mock()
        good.raise_for_status = Mock()
        good.json = Mock(return_value={"data": {"ok": 1}})
        mock_post.side_effect = [bad, good]

        result = nb.buffer_graphql("query { x }", retries=2)

        self.assertEqual(result, {"ok": 1})
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once()

    @patch("notify_buffer.time.sleep")
    @patch("notify_buffer.requests.post")
    def test_buffer_graphql_does_not_retry_permanent_graphql_errors(self, mock_post, mock_sleep):
        bad = Mock()
        bad.raise_for_status = Mock()
        bad.json = Mock(return_value={"errors": [{"message": "Cannot query field foo"}]})
        mock_post.return_value = bad

        with self.assertRaises(ValueError):
            nb.buffer_graphql("query { x }", retries=3)
        self.assertEqual(mock_post.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("notify_buffer.get_buffer_channels")
    def test_main_skips_channel_b_if_token_missing(self, mock_ch):
        with patch.object(nb, "BUFFER_TOKEN_A", "tok_channel_a"),              patch.object(nb, "BUFFER_TOKEN_B", ""),              patch.object(nb, "ARTIST", "Channel B"):
            nb.main()
        mock_ch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
