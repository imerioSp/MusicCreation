"""Auth fail-closed del bridge interno server-to-server (GUI -> bot Python)."""
import os
import unittest
from unittest.mock import patch

from tests.support._test_env import ensure_vercel_bot_on_path, install_test_env

install_test_env({"INTERNAL_API_SECRET": "internal-test-secret"})
ensure_vercel_bot_on_path()

from api import webhook as wh


class TestInternalApiAuth(unittest.TestCase):
    def setUp(self):
        self.client = wh.app.test_client()

    def test_health_without_secret_is_denied(self):
        resp = self.client.get("/api/internal/health")
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(resp.get_json()["ok"])

    def test_health_with_wrong_secret_is_denied(self):
        resp = self.client.get("/api/internal/health", headers={"X-Internal-Secret": "wrong"})
        self.assertEqual(resp.status_code, 401)

    def test_health_with_valid_secret_is_allowed(self):
        resp = self.client.get(
            "/api/internal/health", headers={"X-Internal-Secret": "internal-test-secret"}
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["status"], "ok")

    def test_unconfigured_secret_denies_even_empty_header(self):
        # Fail-closed: senza secret configurato nessuna richiesta passa,
        # nemmeno una con header vuoto.
        with patch.dict(os.environ, {"INTERNAL_API_SECRET": ""}, clear=False):
            resp = self.client.get("/api/internal/health", headers={"X-Internal-Secret": ""})
        self.assertEqual(resp.status_code, 401)

    def test_configured_secret_denies_empty_header(self):
        resp = self.client.get("/api/internal/health", headers={"X-Internal-Secret": ""})
        self.assertEqual(resp.status_code, 401)

    def test_dashboard_requires_secret(self):
        resp = self.client.get("/api/internal/dashboard")
        self.assertEqual(resp.status_code, 401)


if __name__ == "__main__":
    unittest.main()
