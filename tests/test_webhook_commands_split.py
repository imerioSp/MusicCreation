"""Regressioni dello split webhook (P2.2): i comandi devono funzionare dai moduli."""
import base64
import json
import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env()
ensure_vercel_bot_on_path()

import api.webhook as wh
import api.webhook_commands as wc


class _Resp:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload or {}
        self.status_code = status_code

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class TestWebhookCommandsSplit(unittest.TestCase):
    def test_spese_command_renders_without_name_error(self):
        subs = [{
            "service": "Test Service",
            "status": "active",
            "amount_eur": 10,
            "frequency": "monthly",
            "next_renewal_date": "2026-01-01",
            "account": "acct",
        }]
        content = base64.b64encode(json.dumps(subs).encode()).decode()
        resp = _Resp({"content": content})
        with patch.object(wh, "_http_get", return_value=resp), patch.object(wh, "tg_post") as tg:
            wc.handle_spese_command(123)
        text = tg.call_args[0][1]["text"]
        self.assertIn("Scadenzario Abbonamenti Attivi", text)
        self.assertIn("Test Service", text)
        self.assertNotIn("Errore lettura", text)

    def test_status_command_renders_without_name_error(self):
        resp = _Resp({"workflow_runs": [{
            "status": "completed",
            "conclusion": "success",
            "name": "CI",
            "created_at": "2026-01-01T10:00:00Z",
            "html_url": "https://example.test/run",
        }]})
        with patch.object(wh, "_http_get", return_value=resp), patch.object(wh, "tg_post") as tg:
            wc.handle_status_command(123)
        text = tg.call_args[0][1]["text"]
        self.assertIn("Stato Ultimi Workflow GitHub Actions", text)
        self.assertIn("CI", text)
        self.assertNotIn("Errore /status", text)

    def test_curators_command_renders_without_name_error(self):
        with patch.object(wh, "_gh_get_json_content", return_value=[]), patch.object(wh, "tg_post") as tg:
            wc.handle_curators_command(123)
        text = tg.call_args[0][1]["text"]
        self.assertIn("CRM Curatori Spotify", text)
        self.assertNotIn("Errore /curators", text)


if __name__ == "__main__":
    unittest.main()
