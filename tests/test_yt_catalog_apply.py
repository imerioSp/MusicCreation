import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")
os.environ.setdefault("YT_CLIENT_ID", "cid")
os.environ.setdefault("YT_CLIENT_SECRET", "csec")
os.environ.setdefault("YT_REFRESH_TOKEN_ITPHONK", "rt_itp")
os.environ.setdefault("YT_REFRESH_TOKEN_SPIM", "rt_spim")

import yt_catalog_apply as yca


def _sample_proposal(pid="b1_vid1", batch_id="b1", status="approved_all", thumb_path=None):
    return {
        "id": pid,
        "batch_id": batch_id,
        "channel": "itphonk",
        "video_id": "vid1",
        "status": status,
        "prompt_version": 2,
        "preview_thumb_path": thumb_path,
        "current": {"views": 500, "views_per_day": 12.5},
        "proposed": {
            "new_title": "Optimized Phonk Track",
            "new_description": "Nuova descrizione\n#phonk",
            "new_tags": ["#phonk", "brazilian funk"],
            "category_id": "10",
            "default_language": "en",
            "default_audio_language": "en",
        },
    }


class TestYtCatalogApply(unittest.TestCase):
    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_meta_only(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "id": "vid1",
                "snippet": {"title": "Old", "description": "Old", "categoryId": "22"},
                "status": {"privacyStatus": "public"},
            }]
        }
        mock_get_yt.return_value = mock_yt

        parts = yca.apply_single(_sample_proposal(), "meta")
        self.assertEqual(parts, ["SEO+Config"])
        mock_yt.videos().update.assert_called_once()
        body = mock_yt.videos().update.call_args.kwargs["body"]
        self.assertEqual(body["snippet"]["title"], "Optimized Phonk Track")
        self.assertEqual(body["snippet"]["tags"], ["phonk", "brazilian funk"])
        self.assertEqual(body["snippet"]["categoryId"], "10")
        self.assertEqual(body["status"]["selfDeclaredMadeForKids"], False)
        mock_yt.thumbnails().set.assert_not_called()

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

    @patch("yt_catalog_apply.MediaFileUpload")
    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_thumb_only_skips_metadata_update(self, mock_get_yt, mock_media):
        mock_yt = MagicMock()
        mock_get_yt.return_value = mock_yt

        with tempfile.TemporaryDirectory() as tmpdir:
            thumb_file = Path(tmpdir) / "preview.jpg"
            thumb_file.write_bytes(b"fake-jpg-bytes")

            parts = yca.apply_single(_sample_proposal(thumb_path=str(thumb_file)), "thumb")
            self.assertEqual(parts, ["Copertina"])
            mock_yt.videos().update.assert_not_called()
            mock_yt.thumbnails().set.assert_called_once()

    @patch("yt_catalog_apply.requests.post")
    @patch("yt_catalog_apply.apply_single", return_value=["SEO+Config", "Copertina"])
    def test_main_batch_all_applies_only_approved_batch_and_logs_history(self, mock_apply, mock_post):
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
            mock_post.assert_called_once()
            saved_props = yca.load_json(prop_path, [])
            saved_hist = yca.load_json(hist_path, [])
            self.assertEqual(saved_props[0]["status"], "applied_all")
            self.assertEqual(saved_props[1]["status"], "rejected")
            self.assertEqual(len(saved_hist), 1)
            self.assertFalse(saved_hist[0]["evaluated"])
            self.assertEqual(saved_hist[0]["views_before"], 500)


if __name__ == "__main__":
    unittest.main()
