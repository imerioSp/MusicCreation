import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_quality_tracker as aqt
import buffer_spotify_relaunch as bsr


class TestSprint4Refinement(unittest.TestCase):
    def test_relaunch_copies_uses_smart_link_when_configured_and_spotify_by_default(self):
        rel = {
            "artist": "ItPhonk",
            "title": "Tiki Taka",
            "spotify_url": "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu",
        }
        with patch.dict(os.environ, {"SMART_LINK_BASE_URL": ""}, clear=False):
            default_copies = bsr.build_relaunch_copies(rel)
        self.assertIn("https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu", default_copies["threads"])

        smart_copies = bsr.build_relaunch_copies(rel, smart_link_base="https://music-creation-psi.vercel.app/")
        self.assertIn("https://music-creation-psi.vercel.app/go/tiki_taka", smart_copies["threads"])
        self.assertLessEqual(smart_copies["threads"].count("#"), 1)

    def test_sync_domain_feedback_is_idempotent_and_updates_quality_history(self):
        try:
            import optimize_prompts as op
        except ImportError:
            self.skipTest("google-genai non installato in locale")

        with tempfile.TemporaryDirectory() as tmp:
            qfile = Path(tmp) / "ai_quality_history.json"
            history = [
                {"id": "1", "quality_rating": "top", "text_model_used": "openrouter/strong:free"},
                {"id": "2", "quality_rating": "low", "text_model_used": "openrouter/weak:free"},
                {"id": "3", "quality_rating": "top", "text_model_used": "openrouter/strong:free", "ai_feedback_synced": True},
            ]
            n1 = op.sync_domain_feedback_to_quality_tracker(history, history_file=qfile)
            self.assertEqual(n1, 2)
            self.assertTrue(history[0]["ai_feedback_synced"])
            self.assertTrue(history[1]["ai_feedback_synced"])

            # Seconda chiamata: 0 nuovi voti sincronizzati
            n2 = op.sync_domain_feedback_to_quality_tracker(history, history_file=qfile)
            self.assertEqual(n2, 0)

            strong_adj = aqt.get_model_quality_adjustment("openrouter_free", "openrouter/strong:free", "song_lyrics", history_file=qfile)
            weak_adj = aqt.get_model_quality_adjustment("openrouter_free", "openrouter/weak:free", "song_lyrics", history_file=qfile)
            self.assertGreater(strong_adj, weak_adj)

    def test_pr_diff_review_artifact_is_removed(self):
        repo_root = Path(__file__).resolve().parents[1]
        self.assertFalse((repo_root / "pr_diff_review.txt").exists())


if __name__ == "__main__":
    unittest.main()
