import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("TELEGRAM_TOKEN", "123456:TESTTOKEN")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999999")

import yt_catalog_apply as ycap


class TestYtApplyMetadataFix(unittest.TestCase):
    def test_normalize_bcp47_lang_handles_names_and_invalid_values(self):
        self.assertEqual(ycap._normalize_bcp47_lang("Italian"), "it")
        self.assertEqual(ycap._normalize_bcp47_lang("pt_br"), "pt-BR")
        self.assertEqual(ycap._normalize_bcp47_lang("cs"), "cs")
        self.assertIsNone(ycap._normalize_bcp47_lang("none"))
        self.assertIsNone(ycap._normalize_bcp47_lang("auto"))
        self.assertIsNone(ycap._normalize_bcp47_lang("invalid language string"))

    def test_extract_http_error_detail_parses_google_json(self):
        err = Exception("raw")
        err.content = b'{"error": {"message": "The request metadata specifies an invalid defaultAudioLanguage.", "errors": [{"reason": "invalidVideoMetadata"}]}}'
        self.assertEqual(
            ycap._extract_http_error_detail(err),
            "invalidVideoMetadata: The request metadata specifies an invalid defaultAudioLanguage.",
        )

    @patch("yt_catalog_apply.get_youtube_service")
    def test_apply_single_uses_clean_snippet_and_retries_on_400(self, mock_get_yt):
        mock_yt = MagicMock()
        mock_get_yt.return_value = mock_yt
        mock_yt.videos().list().execute.return_value = {
            "items": [{
                "snippet": {
                    "title": "Old",
                    "description": "Old desc",
                    "categoryId": "10",
                    "publishedAt": "2026-11-20T10:00:00Z",
                    "channelId": "UC123",
                    "thumbnails": {"default": {"url": "https://img"}},
                },
                "status": {"privacyStatus": "public"},
            }]
        }
        mock_yt.videos().update().execute.side_effect = [
            RuntimeError("HttpError 400 The request metadata is invalid"),
            {"id": "HKynixBJWCg"},
        ]

        proposal = {
            "id": "b1_HKynixBJWCg",
            "channel": "spim",
            "video_id": "HKynixBJWCg",
            "current": {"is_short": False, "duration_s": 120},
            "proposed": {
                "new_title": "Valid Track Title",
                "new_description": "Clean description #music",
                "new_tags": ["music", 'bad"tag', "ai cover"],
                "category_id": "10",
                "default_language": "Italian",
                "default_audio_language": "Italian",
            },
        }
        parts = ycap.apply_single(proposal, "meta")
        self.assertIn("SEO+Config", parts)

        update_bodies = [
            c.kwargs["body"]
            for c in mock_yt.videos().update.call_args_list
            if "body" in c.kwargs
        ]
        self.assertGreaterEqual(len(update_bodies), 2)
        first_body, second_body = update_bodies[0], update_bodies[1]
        self.assertNotIn("publishedAt", first_body["snippet"])
        self.assertNotIn("thumbnails", first_body["snippet"])
        self.assertEqual(first_body["snippet"]["defaultLanguage"], "it")

        self.assertNotIn("defaultLanguage", second_body["snippet"])
        self.assertNotIn("defaultAudioLanguage", second_body["snippet"])


if __name__ == "__main__":
    unittest.main()
