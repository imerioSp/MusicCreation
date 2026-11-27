import unittest
from unittest.mock import MagicMock, patch

import yt_drive_matcher as ydm


class TestYtDriveMatcher(unittest.TestCase):
    def test_match_video_to_drive_folder_handles_dated_and_human_names(self):
        folders = [
            {
                "root_folder_id": "F1",
                "folder_name": "2026-11-27_0609_saluta_antonio_funk",
                "norm_name": ydm._normalize_text("2026-11-27_0609_saluta_antonio_funk"),
                "tokens": ydm._significant_tokens("2026-11-27_0609_saluta_antonio_funk"),
            },
            {
                "root_folder_id": "F2",
                "folder_name": "Gata Only (Adattamento Italiano Dance)",
                "norm_name": ydm._normalize_text("Gata Only (Adattamento Italiano Dance)"),
                "tokens": ydm._significant_tokens("Gata Only (Adattamento Italiano Dance)"),
            },
        ]
        m1 = ydm.match_video_to_drive_folder("Saluta Antonio Funk | Brazilian Phonk", folders)
        self.assertIsNotNone(m1)
        self.assertEqual(m1["root_folder_id"], "F1")

        m2 = ydm.match_video_to_drive_folder("Gata Only (Testo Italiano Dance) | Adattamento AI", folders)
        self.assertIsNotNone(m2)
        self.assertEqual(m2["root_folder_id"], "F2")

        m3 = ydm.match_video_to_drive_folder("Brano Completamente Diverso", folders)
        self.assertIsNone(m3)

    def test_detect_srt_language_and_missing_caption_filter(self):
        self.assertEqual(ydm.detect_srt_language("gata_only_it_lyrics.srt", fallback_lang="en"), "it")
        self.assertEqual(ydm.detect_srt_language("track_cs.srt", fallback_lang="it"), "cs")
        self.assertEqual(ydm.detect_srt_language("lyrics.srt", fallback_lang="fr"), "fr")

        mock_yt = MagicMock()
        mock_yt.captions().list().execute.return_value = {
            "items": [
                {"snippet": {"language": "it", "trackKind": "ASR"}},
                {"snippet": {"language": "en", "trackKind": "standard"}},
            ]
        }
        langs = ydm.list_existing_caption_languages(mock_yt, "vid123")
        self.assertIn("en", langs)
        self.assertNotIn("it", langs)

    def test_detect_srt_language_normalizes_fallback_names_and_regions(self):
        self.assertEqual(ydm.detect_srt_language("lyrics.srt", fallback_lang="Italian"), "it")
        self.assertEqual(ydm.detect_srt_language("lyrics.srt", fallback_lang="en-US"), "en")
        self.assertEqual(ydm.detect_srt_language("lyrics.srt", fallback_lang="cs_CZ"), "cs")
        self.assertEqual(ydm.detect_srt_language("lyrics.srt", fallback_lang="unknown"), "it")

    def test_detect_srt_language_ignores_ambiguous_iso3_words_in_titles(self):
        # "por"/"ces" sono codici ISO3 ma anche parole comuni: non devono vincere sul fallback.
        self.assertEqual(ydm.detect_srt_language("por_la_noche.srt", fallback_lang="es"), "es")
        self.assertEqual(ydm.detect_srt_language("ces_reves.srt", fallback_lang="fr"), "fr")
        # I codici ISO3 restano validi se espliciti (in coda o tra parentesi).
        self.assertEqual(ydm.detect_srt_language("track_ita.srt", fallback_lang="en"), "it")
        self.assertEqual(ydm.detect_srt_language("track_ita_final.srt", fallback_lang="en"), "it")
        self.assertEqual(ydm.detect_srt_language("song_(cze).srt", fallback_lang="en"), "cs")

    def test_detect_srt_language_matches_accented_language_names(self):
        self.assertEqual(ydm.detect_srt_language("song_čeština.srt", fallback_lang="en"), "cs")
        self.assertEqual(ydm.detect_srt_language("song_(français).srt", fallback_lang="en"), "fr")
        self.assertEqual(ydm.detect_srt_language("song_español.srt", fallback_lang="en"), "es")

    @patch("yt_drive_matcher._rclone_cat", return_value="1\n00:00:01,000 --> 00:00:03,000\nCiao!\n")
    def test_upload_missing_srts_to_youtube_inserts_caption(self, mock_cat):
        mock_yt = MagicMock()
        mock_yt.captions().list().execute.return_value = {"items": []}
        uploaded, warns = ydm.upload_missing_srts_to_youtube(
            mock_yt,
            "vid_srt_1",
            [{
                "root_folder_id": "F2",
                "folder_name": "Gata Only",
                "file_name": "gata_only_it_lyrics.srt",
                "language": "it",
            }],
        )
        self.assertEqual(uploaded, ["it"])
        self.assertEqual(warns, [])
        mock_yt.captions().insert.assert_called_once()


if __name__ == "__main__":
    unittest.main()
