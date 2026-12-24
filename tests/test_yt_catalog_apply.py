import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support._test_env import install_test_env

install_test_env()

import yt_catalog_apply as yca


def _sample_proposal(pid="b1_vid1", batch_id="b1", status="approved_all", thumb_path=None):
    return {
        "id": pid,
        "batch_id": batch_id,
        "channel": "channel_b",
        "video_id": "vid1",
        "status": status,
        "prompt_version": 2,
        "preview_thumb_path": thumb_path,
        "current": {"views": 500, "views_per_day": 12.5},
        "proposed": {
            "new_title": "Optimized <Phonk> Track",
            "new_description": "Nuova descrizione\n#phonk",
            "new_tags": ["#phonk", "brazilian funk"],
            "category_id": "10",
            "default_language": "en",
            "default_audio_language": "en",
        },
    }


class TestYtCatalogApply(unittest.TestCase):
    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_meta_only_sanitizes_and_preserves_spotify_link(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {
                    "title": "Old",
                    "description": "Spotify: https://open.spotify.com/track/999",
                    "categoryId": "22",
                },
                "status": {"privacyStatus": "public"},
            }]
        }
        mock_get_yt.return_value = mock_yt

        parts = yca.apply_single(_sample_proposal(), "meta")
        self.assertEqual(parts, ["SEO+Config"])
        body = mock_yt.videos().update.call_args.kwargs["body"]
        self.assertEqual(body["snippet"]["title"], "Optimized Phonk Track")
        self.assertIn("https://open.spotify.com/track/999", body["snippet"]["description"])
        self.assertEqual(body["snippet"]["tags"], ["phonk", "brazilian funk"])
        mock_yt.thumbnails().set.assert_not_called()

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_keeps_ai_flag_active_and_preserves_made_for_kids(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "Old", "description": "Old", "categoryId": "10"},
                "status": {"privacyStatus": "public", "madeForKids": True, "containsSyntheticMedia": False},
            }]
        }
        mock_get_yt.return_value = mock_yt

        yca.apply_single(_sample_proposal(), "meta")
        status = mock_yt.videos().update.call_args.kwargs["body"]["status"]
        self.assertTrue(status["containsSyntheticMedia"])
        self.assertTrue(status["madeForKids"])

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_channel_meta_normalizes_language_names(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_get_yt.return_value = mock_yt
        mock_yt.channels().list().execute.return_value = {
            "items": [{"id": "UC1", "brandingSettings": {"channel": {"description": "old"}}}]
        }

        parts = yca.apply_channel_meta({"channel": "channel_b", "proposed": {"default_language": "Italian"}})
        self.assertEqual(parts, ["Channel SEO"])
        body = mock_yt.channels().update.call_args.kwargs["body"]
        self.assertEqual(body["brandingSettings"]["channel"]["defaultLanguage"], "it")

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_thumb_only_raises_if_preview_missing(self, mock_get_yt):
        mock_get_yt.return_value = MagicMock()
        with self.assertRaises(FileNotFoundError):
            yca.apply_single(_sample_proposal(thumb_path="/nonexistent/cover.jpg"), "thumb")

    @patch("yt_catalog_apply.MediaFileUpload")
    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_all_uploads_thumbnail_and_removes_preview(self, mock_get_yt, mock_media):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "Old", "description": "Old", "categoryId": "10"},
                "status": {"privacyStatus": "public"},
            }]
        }
        mock_get_yt.return_value = mock_yt

        with tempfile.TemporaryDirectory() as tmpdir:
            thumb_file = Path(tmpdir) / "preview.jpg"
            thumb_file.write_bytes(b"fake-jpg-bytes")

            parts = yca.apply_single(_sample_proposal(thumb_path=str(thumb_file)), "all")
            self.assertEqual(parts, ["SEO+Config", "Copertina"])
            mock_yt.videos().update.assert_called_once()
            mock_yt.thumbnails().set.assert_called_once()
            self.assertFalse(thumb_file.exists())

    @patch("yt_catalog_apply.tg_post_safe")
    @patch("yt_catalog_apply.apply_single", return_value=["SEO+Config", "Copertina"])
    def test_main_batch_all_applies_only_approved_batch_and_logs_history(self, mock_apply, mock_tg):
        with tempfile.TemporaryDirectory() as tmpdir:
            prop_path = os.path.join(tmpdir, "proposals.json")
            hist_path = os.path.join(tmpdir, "history.json")
            initial = [
                _sample_proposal(pid="b9_v1", batch_id="b9", status="approved_batch"),
                _sample_proposal(pid="b9_v2", batch_id="b9", status="rejected"),
            ]
            with open(prop_path, "w", encoding="utf-8") as f:
                json.dump(initial, f)
            with open(hist_path, "w", encoding="utf-8") as f:
                json.dump([], f)

            with patch.object(yca, "PROPOSALS_FILE", prop_path), \
                 patch.object(yca, "HISTORY_FILE", hist_path), \
                 patch.object(yca, "TARGET_ID", "b9"), \
                 patch.object(yca, "APPLY_MODE", "batch_all"):
                yca.main()

            mock_apply.assert_called_once()
            mock_tg.assert_called_once()
            saved_props = yca.load_json(prop_path, [])
            saved_hist = yca.load_json(hist_path, [])
            self.assertEqual(saved_props[0]["status"], "applied_all")
            self.assertEqual(saved_props[1]["status"], "rejected")
            self.assertEqual(len(saved_hist), 1)
            self.assertEqual(saved_hist[0]["views_before"], 500)



    @patch("yt_catalog_apply.tg_post_safe")
    @patch("yt_catalog_apply.apply_single", return_value=["SEO+Config"])
    def test_main_batch_meta_applies_only_meta(self, mock_apply, mock_tg):
        with tempfile.TemporaryDirectory() as tmpdir:
            prop_path = os.path.join(tmpdir, "proposals.json")
            hist_path = os.path.join(tmpdir, "history.json")
            initial = [
                _sample_proposal(pid="b10_v1", batch_id="b10", status="approved_batch_meta"),
                _sample_proposal(pid="b10_v2", batch_id="b10", status="pending"),
            ]
            with open(prop_path, "w", encoding="utf-8") as f:
                json.dump(initial, f)
            with open(hist_path, "w", encoding="utf-8") as f:
                json.dump([], f)

            with patch.object(yca, "PROPOSALS_FILE", prop_path),                  patch.object(yca, "HISTORY_FILE", hist_path),                  patch.object(yca, "TARGET_ID", "b10"),                  patch.object(yca, "APPLY_MODE", "batch_meta"):
                yca.main()

            mock_apply.assert_called_once()
            self.assertEqual(mock_apply.call_args.args[1], "meta")
            saved_props = yca.load_json(prop_path, [])
            self.assertEqual(saved_props[0]["status"], "applied_meta")
            self.assertEqual(saved_props[1]["status"], "pending")


    def test_recover_lyrics_and_sections_only_when_available(self):
        self.assertEqual(yca._recover_lyrics_and_sections("vid_unknown", "Solo link https://youtu.be/1", duration_s=0), "")
        rec = yca._recover_lyrics_and_sections(
            "vid_with_lyrics",
            "Descrizione base",
            duration_s=120.0,
        )
        self.assertEqual(rec, "")

if __name__ == "__main__":
    unittest.main()
