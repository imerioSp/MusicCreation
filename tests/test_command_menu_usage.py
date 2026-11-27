import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vercel_bot"))

os.environ["TELEGRAM_TOKEN"] = "123456:TESTTOKEN"
os.environ["GITHUB_TOKEN"] = "ghp_test"
os.environ["ALLOWED_USER_ID"] = "42"

from api import command_usage as cu
from api import webhook as wh


class TestCommandMenuUsage(unittest.TestCase):
    def setUp(self):
        cu.clear_usage_cache()
        self.client = wh.app.test_client()

    def test_catalog_contains_all_bot_commands_and_orders_most_used_first(self):
        usage = {"counts": {"ytaudit": 12, "digest": 8, "costi": 5, "pending": 15}}
        tg_cmds = cu.build_telegram_commands_payload(usage)
        names = [c["command"] for c in tg_cmds]

        for required in (
            "pending", "digest", "status", "ytaudit", "ytplaylists", "ytstats",
            "socialaudit", "ideas", "genera", "tracks", "costi", "spese",
            "curators", "prompts", "optimize", "pulse", "menu", "syncmenu", "help",
        ):
            self.assertIn(required, names)

        self.assertEqual(names[:4], ["pending", "ytaudit", "digest", "costi"])
        self.assertIn("⭐", tg_cmds[0]["description"])
        self.assertIn("(15×)", tg_cmds[0]["description"])

    def test_build_menu_message_highlights_top_used_and_quick_buttons(self):
        usage = {"counts": {"costi": 9, "ytaudit": 4}}
        text, markup = cu.build_menu_message(usage)
        self.assertIn("Più usati da te", text)
        self.assertIn("/costi <code>(9×)</code>", text)
        self.assertIn("/socialaudit", text)
        self.assertIn("/ytplaylists", text)
        self.assertIn("/syncmenu", text)

        first_btn = markup["inline_keyboard"][0][0]
        self.assertEqual(first_btn["callback_data"], "menu_run:costi")
        last_btn = markup["inline_keyboard"][-1][0]
        self.assertEqual(last_btn["callback_data"], "menu_sync:1")

    @patch("api.webhook.tg_post")
    def test_menu_command_and_syncmenu_command(self, mock_tg):
        resp = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/menu"}})
        self.assertEqual(resp.status_code, 200)
        sent = mock_tg.call_args.args[1]
        self.assertIn("Dashboard Comandi MusicCreation", sent["text"])
        self.assertIn("reply_markup", sent)

        mock_tg.reset_mock()
        resp2 = self.client.post("/api/webhook", json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": "/syncmenu"}})
        self.assertEqual(resp2.status_code, 200)
        methods = [c.args[0] for c in mock_tg.call_args_list]
        self.assertIn("setMyCommands", methods)
        self.assertIn("sendMessage", methods)

    @patch("api.webhook.tg_post")
    @patch("api.webhook.handle_status_command")
    def test_menu_run_callback_executes_command_and_records_usage(self, mock_status, mock_tg):
        update = {
            "callback_query": {
                "id": "cb_m1",
                "from": {"id": 42},
                "message": {"chat": {"id": 10}, "message_id": 90},
                "data": "menu_run:status",
            }
        }
        resp = self.client.post("/api/webhook", json=update)
        self.assertEqual(resp.status_code, 200)
        mock_status.assert_called_once_with(10)
        stats = cu.get_usage_stats("imerioSp", "MusicCreation", {"Authorization": "Bearer ghp_test"})
        self.assertEqual(stats["counts"].get("status"), 1)


if __name__ == "__main__":
    unittest.main()
