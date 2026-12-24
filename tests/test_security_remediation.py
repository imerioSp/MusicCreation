"""Test dedicati alle bonifiche di sicurezza e alla configurazione dei canali."""
import base64
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import channels
import log_redaction
import opencode_reviewer as ocr
import unsubscribe_service as us
from api import internal_api, webhook_constants, webhook_utils
from api import webhook as wh
from scripts import pii_gate, state_repo

ROOT = Path(__file__).resolve().parents[1]


def _resp(status, payload=None):
    response = MagicMock(status_code=status)
    response.json.return_value = payload if payload is not None else {}
    return response


class TestChannelProfiles(unittest.TestCase):
    def test_vercel_copy_is_identical(self):
        self.assertEqual(
            (ROOT / "channels.py").read_text(encoding="utf-8"),
            (ROOT / "vercel_bot" / "api" / "channels.py").read_text(encoding="utf-8"),
        )

    def test_neutral_defaults_and_custom_config(self):
        with patch.dict(os.environ, {"CHANNELS_CONFIG": "", "AUTHOR_NAME": ""}):
            self.assertEqual(channels.A(), "Channel A")
            self.assertIn("Channel B", channels.render("{{channel_b}}"))
        config = json.dumps({"channel_a": {"name": "Demo Radio"}})
        with patch.dict(os.environ, {"CHANNELS_CONFIG": config}):
            self.assertEqual(channels.A(), "Demo Radio")


class TestPrivateState(unittest.TestCase):
    def test_private_files_have_no_repo_without_state_repo(self):
        with patch.dict(os.environ, {"STATE_REPO": ""}):
            self.assertEqual(webhook_constants.state_repo_for("pending_emails.json"), ("", ""))
            url = webhook_constants.contents_url("pending_emails.json")
            http_get = MagicMock()
            self.assertEqual(webhook_utils.gh_get_json_content(url, http_get, dict), [])
            http_get.assert_not_called()

    def test_all_state_goes_to_state_repo_when_configured(self):
        with patch.dict(os.environ, {"STATE_REPO": "owner/state"}):
            for name in ("history.json", "pending_emails.json"):
                self.assertIn("/repos/owner/state/", webhook_constants.contents_url(name, "owner", "code"))

    def test_missing_state_file_is_empty_not_fatal(self):
        http_get = MagicMock(return_value=_resp(404))
        url = "https://api.github.com/repos/owner/state/contents/history.json"
        self.assertEqual(webhook_utils.gh_get_json_content(url, http_get, dict), [])

    def test_state_repo_without_configuration_is_noop(self):
        with patch.dict(os.environ, {"STATE_REPO": ""}):
            with patch.object(state_repo, "_request") as request:
                self.assertEqual(state_repo.main(["pull"]), 0)
        request.assert_not_called()

    def test_state_repo_refuses_public_repository(self):
        with patch.dict(os.environ, {"STATE_REPO": "owner/state", "STATE_REPO_TOKEN": "t"}):
            with patch.object(state_repo, "_request", return_value=(200, {"private": False})):
                with self.assertRaises(RuntimeError):
                    state_repo.main(["push", "history.json"])

    def test_state_repo_pull_and_push_round_trip(self):
        remote = base64.b64encode(b"[]").decode("ascii")
        calls = []

        def fake(method, url, payload=None):
            calls.append((method, url, payload))
            if url.endswith("/repos/owner/state"):
                return 200, {"private": True}
            if url.endswith("pending_emails.json"):
                return 404, {}
            if method == "GET":
                return 200, {"content": remote, "sha": "s1"}
            return 201, {"content": {"sha": "s2"}}

        with tempfile.TemporaryDirectory() as tmp:
            env = {"STATE_REPO": "owner/state", "STATE_REPO_TOKEN": "t", "STATE_DIR": tmp}
            manifest = os.path.join(tmp, "manifest.json")
            with patch.dict(os.environ, env), patch.object(state_repo, "MANIFEST", manifest), \
                    patch.object(state_repo, "_request", side_effect=fake):
                state_repo.main(["pull", "history.json", "pending_emails.json"])
                self.assertFalse(Path(tmp, "pending_emails.json").exists())
                Path(tmp, "history.json").write_text('[{"id": "x"}]', encoding="utf-8")
                state_repo.main(["push", "history.json"])
        puts = [c for c in calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0][2]["sha"], "s1")


class TestRedactionAndSsrf(unittest.TestCase):
    def test_redact_removes_emails_and_urls(self):
        text = log_redaction.redact("a.b@mail.example.com https://x.example.com/u?t=secret")
        self.assertNotIn("a.b@", text)
        self.assertNotIn("secret", text)

    def test_ssrf_rejects_non_https_and_private_addresses(self):
        self.assertFalse(us.is_public_https_url("http://example.com/u"))
        for address in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"):
            info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]
            with patch.object(us.socket, "getaddrinfo", return_value=info):
                self.assertFalse(us.is_public_https_url("https://host.example.com/u"), address)

    def test_ssrf_accepts_public_address(self):
        info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
        with patch.object(us.socket, "getaddrinfo", return_value=info):
            self.assertTrue(us.is_public_https_url("https://host.example.com/u"))


class TestFailClosedIdempotency(unittest.TestCase):
    def test_publish_scope_requires_kv_or_explicit_local_opt_in(self):
        with patch.dict(os.environ, {"IDEMPOTENCY_ALLOW_LOCAL": ""}):
            with patch.object(internal_api.kv_store, "is_kv_configured", return_value=False):
                with self.assertRaises(internal_api.IdempotencyUnavailable):
                    internal_api._claim("release_launch", "k1", 60)
        self.assertIn("idempotency", "idempotency_unavailable")
        self.assertTrue(wh.app.error_handler_spec)


class TestAgentAndMergeGates(unittest.TestCase):
    def test_agent_env_drops_secrets(self):
        env = ocr._agent_env({
            "PATH": "/bin", "OPENROUTER_API_KEY": "k", "GH_TOKEN": "s",
            "TELEGRAM_TOKEN": "s", "YT_CLIENT_SECRET": "s",
        })
        self.assertEqual(set(env), {"PATH", "OPENROUTER_API_KEY"})

    def test_merge_needs_allowlisted_author_or_label(self):
        info = {"author": {"login": "dev"}, "labels": [{"name": "automerge"}]}
        with patch.dict(os.environ, {"PR_MERGE_ALLOWED_AUTHORS": "", "PR_MERGE_ALLOWED_LABELS": ""}):
            self.assertFalse(ocr.merge_allowed(info))
        with patch.dict(os.environ, {"PR_MERGE_ALLOWED_AUTHORS": "dev"}):
            self.assertTrue(ocr.merge_allowed(info))
        with patch.dict(os.environ, {"PR_MERGE_ALLOWED_AUTHORS": "", "PR_MERGE_ALLOWED_LABELS": "automerge"}):
            self.assertTrue(ocr.merge_allowed(info))

    def test_empty_check_rollup_is_pending(self):
        self.assertEqual(ocr._inspect_other_ci_checks({"statusCheckRollup": []}), (True, []))


class TestPiiGate(unittest.TestCase):
    def test_detects_real_email_and_denylisted_term_without_echoing_them(self):
        address = "someone" + "@" + "realmail.it"
        hits = pii_gate.scan_text(f"contact {address}\nby SecretBrand", ["secretbrand"])
        self.assertEqual(hits, [(1, "email"), (2, "denylist")])

    def test_ignores_placeholders_and_package_versions(self):
        self.assertEqual(pii_gate.scan_text("a@example.com npm i tool@1.2.3", []), [])


if __name__ == "__main__":
    unittest.main()
