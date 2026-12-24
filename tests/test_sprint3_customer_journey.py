import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import release_links as rl
from api import smart_links as sl
from api import webhook as wh


class TestSprint3CustomerJourney(unittest.TestCase):
    def setUp(self):
        sl.clear_smart_links_cache()
        self.client = wh.app.test_client()

    def test_release_links_attaches_drive_url_and_finds_press_kit(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "history.json"
            yt_file = Path(tmp) / "youtube_links.txt"
            hfile.write_text(
                json.dumps([{"id": "idea_99", "title": "Enrico Papi Funk", "channel": "Channel B", "status": "approved"}]),
                encoding="utf-8",
            )
            yt_file.write_text("Video: https://youtu.be/ABC123xyz\n", encoding="utf-8")

            ok = rl.attach_release_links_to_history(
                hfile,
                idea_id="idea_99",
                song_name="enrico_papi_funk",
                artist_name="Channel B",
                drive_url="https://drive.google.com/drive/folders/FOLDER99",
                folder_name="2026-12-03_1400_enrico_papi_funk",
                yt_links_path=yt_file,
            )
            self.assertTrue(ok)
            saved = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertEqual(saved[0]["slug"], "enrico_papi_funk")
            self.assertEqual(saved[0]["drive_url"], "https://drive.google.com/drive/folders/FOLDER99")
            self.assertEqual(saved[0]["youtube_url"], "https://youtu.be/ABC123xyz")

            pk = rl.find_press_kit_for_track("Enrico Papi Funk", "Channel B", history_path=hfile)
            self.assertIsNotNone(pk)
            self.assertEqual(pk["drive_url"], "https://drive.google.com/drive/folders/FOLDER99")

    def test_release_links_rejects_non_drive_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            hfile = Path(tmp) / "history.json"
            hfile.write_text(json.dumps([{"id": "i1", "title": "Bad Track", "drive_url": "https://evil.example/x"}]), encoding="utf-8")
            self.assertIsNone(rl.find_press_kit_for_track("Bad Track", history_path=hfile))

    @patch("api.webhook.tg_post")
    @patch("api.webhook.trigger_music_workflow", return_value=(True, "Channel B"))
    def test_genera_wizard_full_flow_1tap_and_force_reply(self, mock_trigger, mock_tg):
        # 1) /genera senza argomenti -> tastiera canali
        r1 = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/genera"}})
        self.assertEqual(r1.status_code, 200)
        kb1 = mock_tg.call_args.args[1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(kb1[0][0]["callback_data"], "gen_wiz:ch:channel_b")

        # 2) Tap su Channel B -> preset Phonk
        mock_tg.reset_mock()
        r2 = self.client.post("/api/webhook", json={
            "callback_query": {
                "id": "cb_w1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 50},
                "data": "gen_wiz:ch:channel_b",
            }
        })
        self.assertEqual(r2.status_code, 200)
        edit_call = [c for c in mock_tg.call_args_list if c.args[0] == "editMessageReplyMarkup"][0]
        self.assertEqual(edit_call.args[1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "gen_wiz:go:channel_b:p1")

        # 3) Tap su preset p1 -> ForceReply con tag [GENWIZ:channel_b:p1]
        mock_tg.reset_mock()
        r3 = self.client.post("/api/webhook", json={
            "callback_query": {
                "id": "cb_w2",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 50},
                "data": "gen_wiz:go:channel_b:p1",
            }
        })
        self.assertEqual(r3.status_code, 200)
        send_call = [c for c in mock_tg.call_args_list if c.args[0] == "sendMessage"][0]
        self.assertIn("[GENWIZ:channel_b:p1]", send_call.args[1]["text"])
        self.assertTrue(send_call.args[1]["reply_markup"]["force_reply"])

        # 4) Reply utente con solo il tema -> avvia trigger_music_workflow
        mock_tg.reset_mock()
        r4 = self.client.post("/api/webhook", json={
            "message": {
                "from": {"id": 42},
                "chat": {"id": 10},
                "text": "Meme Caffè 145 BPM",
                "reply_to_message": {"text": "⚡ Wizard /genera [GENWIZ:channel_b:p1]"},
            }
        })
        self.assertEqual(r4.status_code, 200)
        mock_trigger.assert_called_once()
        self.assertEqual(mock_trigger.call_args.args[0]["prompt"], "Meme Caffè 145 BPM")
        self.assertEqual(mock_trigger.call_args.args[0]["channel"], "Channel B")

    @patch("api.webhook._gh_get_json_content")
    def test_smart_links_catalog_track_redirects_and_no_private_leak(self, mock_gh):
        mock_gh.return_value = [
            {
                "id": "1",
                "title": "Tiki Taka <Live>",
                "slug": "tiki_taka",
                "channel": "Channel B",
                "genre": "Brazilian Phonk",
                "spotify_url": "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu",
                "youtube_video_ids": ["VID999"],
                "drive_url": "https://drive.google.com/drive/folders/PRIVATE_SECRET_ID",
                "prompt": "SECRET PROMPT DATA",
            },
            {
                "id": "2",
                "title": "Evil Redirect",
                "slug": "evil",
                "spotify_url": "https://evil.phish.example/steal",
            },
        ]

        # Catalogo pubblico /go
        r_cat = self.client.get("/go")
        self.assertEqual(r_cat.status_code, 200)
        html_cat = r_cat.get_data(as_text=True)
        self.assertIn("Tiki Taka &lt;Live&gt;", html_cat)
        self.assertNotIn("PRIVATE_SECRET_ID", html_cat)
        self.assertNotIn("SECRET PROMPT DATA", html_cat)
        self.assertNotIn("evil.phish.example", html_cat)

        # Pagina singolo brano /go/tiki_taka
        r_tr = self.client.get("/go/tiki_taka")
        self.assertEqual(r_tr.status_code, 200)
        self.assertIn("/go/tiki_taka?to=spotify", r_tr.get_data(as_text=True))

        # Redirect sicuro Spotify e YouTube
        r_sp = self.client.get("/go/tiki_taka?to=spotify")
        self.assertEqual(r_sp.status_code, 302)
        self.assertEqual(r_sp.headers["Location"], "https://open.spotify.com/album/1cmEUAJJ5hXDFWGVifTzbu")

        r_yt = self.client.get("/go/tiki_taka?to=youtube")
        self.assertEqual(r_yt.status_code, 302)
        self.assertEqual(r_yt.headers["Location"], "https://youtu.be/VID999")

        # Slug inesistente o con URL malevolo -> 404 sicuro
        r_404 = self.client.get("/go/evil")
        self.assertEqual(r_404.status_code, 404)

    def test_fan_request_pipeline_helper_builds_standard_and_translation_ideas(self):
        try:
            import comments_monitor as cm
        except ImportError:
            self.skipTest("google-genai non installato in locale")

        dec = cm.CommentReplyDecision(
            should_reply=True,
            category="request_idea_lang",
            reason_it="Richiede versione in spagnolo",
            reply_text="Ottima idea!",
        )
        idea = cm.build_fan_request_idea(
            {"raw_comment_id": "c_fan_1", "platform": "youtube", "channel": "channel_a", "author": "Luca", "text": "Fatela in spagnolo!"},
            dec,
            ts=1796300000,
            idx=1,
        )
        self.assertIsNotNone(idea)
        self.assertEqual(idea["channel"], "Channel A (Traduzioni)")
        self.assertEqual(idea["market"], "Spanish")
        txt, kb = cm.build_fan_idea_telegram_card(idea)
        self.assertIn("RICHIESTA FAN", txt)
        self.assertEqual(kb["inline_keyboard"][0][0]["callback_data"], "approve_grok:fan_1796300000_1")


if __name__ == "__main__":
    unittest.main()
