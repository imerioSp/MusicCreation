import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_comments_workflow_filename_kept_for_dispatch_stability(self):
        # Decisione: il workflow resta `comments_monitor_cron.yml` (solo
        # dispatch on-demand) per preservare i riferimenti del bot Telegram e
        # dei test senza rischi di regressioni di dispatch.
        wf_dir = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        wf_path = wf_dir / "comments_monitor_cron.yml"
        self.assertTrue(wf_path.is_file(), "comments_monitor_cron.yml deve restare presente")
        variants = [p.name for p in wf_dir.glob("comments_monitor*.yml")]
        self.assertEqual(variants, ["comments_monitor_cron.yml"], "nessun duplicato/rinominato del workflow commenti ammesso")
        # Il dispatch del bot deve puntare esattamente al file esistente.
        from api import extra_commands as ec

        src = Path(ec.__file__).read_text(encoding="utf-8")
        self.assertIn('"comments_monitor_cron.yml"', src)

    def test_comments_workflow_is_on_demand_without_cron_schedule(self):
        wf_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "comments_monitor_cron.yml"
        lines = wf_path.read_text(encoding="utf-8").splitlines()
        # Blocco YAML di primo livello `on:` (evita dipendenza da PyYAML, che
        # inoltre interpreta la chiave `on` come booleano True in YAML 1.1)
        on_block = []
        in_on = False
        for line in lines:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line[0].isspace():
                in_on = line.rstrip(":").strip() == "on"
                if in_on:
                    continue
            if in_on:
                if line[0].isspace():
                    on_block.append(line)
                else:
                    in_on = False
        self.assertTrue(on_block, "manca la sezione `on:` nel workflow")
        self.assertTrue(any(l.lstrip() == "workflow_dispatch:" for l in on_block))
        self.assertFalse(any(l.lstrip().startswith("schedule:") for l in on_block))
        self.assertTrue(any(l.lstrip() == "notify_if_empty:" for l in on_block))


if __name__ == "__main__":
    unittest.main()
