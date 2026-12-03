import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

from api import command_usage as cu
from api import webhook as wh


class TestYtCommentCommand(unittest.TestCase):
    def setUp(self):
        cu.clear_usage_cache()
        self.client = wh.app.test_client()

    @patch("api.webhook.tg_post")
    @patch("api.extra_commands._gh_dispatch", return_value=(True, 204))
    def test_ytcomment_and_alias_dispatch_comments_workflow(self, mock_disp, mock_tg):
        for text in ("/ytcomment", "/commenti"):
            mock_disp.reset_mock()
            mock_tg.reset_mock()
            resp = self.client.post(
                "/api/webhook",
                json={"message": {"from": {"id": 42}, "chat": {"id": 10}, "text": text}},
            )
            self.assertEqual(resp.status_code, 200)
            mock_disp.assert_called_once()
            self.assertEqual(mock_disp.call_args.args[2], "comments_monitor_cron.yml")
            self.assertEqual(mock_disp.call_args.kwargs.get("inputs"), {"notify_if_empty": "true"})
            self.assertIn("Controllo Commenti", mock_tg.call_args.args[1]["text"])

    def test_ytcomment_registered_in_telegram_command_catalog(self):
        tg_cmds = cu.build_telegram_commands_payload({})
        names = [c["command"] for c in tg_cmds]
        self.assertIn("ytcomment", names)
        self.assertEqual(cu.normalize_command("/commenti"), "ytcomment")
        self.assertEqual(cu.normalize_command("/ytcomments"), "ytcomment")

    def test_comments_workflow_is_on_demand_without_cron_schedule(self):
        wf_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "comments_monitor_cron.yml"
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        # PyYAML 1.1 puo' interpretare la chiave `on` come booleano True
        on_cfg = data.get("on") if "on" in data else data.get(True)
        self.assertIsInstance(on_cfg, dict)
        self.assertIn("workflow_dispatch", on_cfg)
        self.assertNotIn("schedule", on_cfg)
        self.assertIn("notify_if_empty", (on_cfg.get("workflow_dispatch") or {}).get("inputs", {}))


if __name__ == "__main__":
    unittest.main()
