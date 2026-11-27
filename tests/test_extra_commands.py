import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ["TELEGRAM_TOKEN"] = "123456:TESTTOKEN"
os.environ["GITHUB_TOKEN"] = "ghp_test"
os.environ["ALLOWED_USER_ID"] = "42"

from api import webhook as wh


class TestExtraCommands(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def _msg_update(self, text, uid=42):
        return {"message": {"from": {"id": uid}, "chat": {"id": 10}, "text": text}}

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_read_json")
    def test_pending_command(self, mock_read, mock_tg):
        mock_read.side_effect = [
            [{"status": "proposed"}, {"status": "approved"}],  # history.json
            [{"status": "pending"}],                           # yt_audit
            [],                                                # emails
            [{"status": "pending"}],                           # unsubs
            [],                                                # yt_playlist_proposals
            [],                                                # social_audit_proposals
            [],                                                # yt_schedule_proposals
        ]
        resp = self.client.post("/api/webhook", json=self._msg_update("/pending"))
        self.assertEqual(resp.status_code, 200)
        sent_text = mock_tg.call_args.args[1]["text"]
        self.assertIn("Elementi in attesa (3)", sent_text)
        self.assertIn("Dettaglio analitico", sent_text)
        self.assertIn("Dettaglio puntuale", sent_text)
        self.assertIn("OK", sent_text)
        self.assertIn("KO", sent_text)

    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_music_workflow", return_value=(True, "ItPhonk"))
    def test_genera_normal_routes_to_github(self, mock_gh, mock_tg):
        resp = self.client.post("/api/webhook", json=self._msg_update("/genera itphonk | Phonk | Test Meme | Italian"))
        self.assertEqual(resp.status_code, 200)
        mock_gh.assert_called_once()
        self.assertIn("Generazione avviata", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_grok_translation", return_value=(True, "HTTP 200"))
    def test_genera_translation_routes_to_grok(self, mock_grok, mock_tg):
        resp = self.client.post("/api/webhook", json=self._msg_update("/genera traduzione | Pop | Hit X in Italiano | Italian"))
        self.assertEqual(resp.status_code, 200)
        mock_grok.assert_called_once()
        self.assertIn("Grok Bot", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_read_json")
    def test_tracks_and_prompts_commands(self, mock_read, mock_tg):
        mock_read.return_value = [
            {"title": "Track 1", "channel": "ItPhonk", "status": "approved", "prompt_version": 2, "quality_rating": "top", "yt_stats": {"views": 500, "score": 120}}
        ]
        resp = self.client.post("/api/webhook", json=self._msg_update("/tracks"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Track 1", mock_tg.call_args.args[1]["text"])

        mock_read.side_effect = [
            {"version": 2, "last_updated": "2026-11-24", "songwriting": {"itphonk": {"learned_guidelines": ["r1", "r2"]}}},
            None,
            None,
            None,
        ]
        resp2 = self.client.post("/api/webhook", json=self._msg_update("/prompts"))
        self.assertEqual(resp2.status_code, 200)
        self.assertIn("v2", mock_tg.call_args.args[1]["text"])

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", side_effect=[(True, 204), (False, 404), (True, 204)])
    def test_optimize_command(self, mock_disp, mock_tg):
        resp = self.client.post("/api/webhook", json=self._msg_update("/optimize"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_disp.call_count, 3)
        self.assertIn("avviato", mock_tg.call_args.args[1]["text"])



    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_music_workflow", return_value=(True, "ItPhonk"))
    def test_genera_quick_mobile_shortcut_without_pipes(self, mock_gh, mock_tg):
        resp = self.client.post("/api/webhook", json=self._msg_update("/genera itphonk Meme Enrico Papi"))
        self.assertEqual(resp.status_code, 200)
        mock_gh.assert_called_once()
        idea_arg = mock_gh.call_args.args[0]
        self.assertEqual(idea_arg["genre"], "Brazilian Phonk")
        self.assertEqual(idea_arg["market"], "Italian")
        self.assertEqual(idea_arg["prompt"], "Meme Enrico Papi")


    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", return_value=(True, 204))
    def test_ytplaylists_command(self, mock_disp, mock_tg):
        resp = self.client.post("/api/webhook", json=self._msg_update("/ytplaylists"))
        self.assertEqual(resp.status_code, 200)
        mock_disp.assert_called_once()
        self.assertIn("Audit Playlist YouTube avviato", mock_tg.call_args.args[1]["text"])


    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_read_json")
    def test_pending_shows_change_descriptions_and_handles_no_yt_audit(self, mock_read, mock_tg):
        mock_read.side_effect = [
            [{"id": "idea_99", "status": "proposed", "title": "Meme Hit", "genre": "Phonk", "market": "Italian", "channel": "ItPhonk", "summary": "Hook 3s"}],
            [],  # yt_audit vuoto (prima causava UnboundLocalError su pid)
            [],  # emails
            [],  # unsubs
            [],  # yt_pl
            [],  # social_aud
            [],  # yt_sch
        ]
        resp = self.client.post("/api/webhook", json=self._msg_update("/pending"))
        self.assertEqual(resp.status_code, 200)
        sent = mock_tg.call_args.args[1]
        self.assertIn("Riepilogo modifiche prima dei pulsanti", sent["text"])
        self.assertIn("Meme Hit", sent["text"])
        self.assertIn("ok idea_99", sent["text"])
        self.assertIn("reply_markup", sent)

if __name__ == "__main__":
    unittest.main()
