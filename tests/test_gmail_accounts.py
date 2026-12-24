"""Test della configurazione centralizzata degli account Gmail."""

import json
import os
import unittest
from unittest.mock import patch

import gmail_accounts


class TestGmailAccounts(unittest.TestCase):
    def test_defaults_are_neutral_and_resolve_aliases(self):
        with patch.dict(os.environ, {}, clear=True):
            accounts = gmail_accounts.get_accounts()
            self.assertEqual(len(accounts), 4)
            self.assertTrue(all(a.email.endswith("@example.com") for a in accounts))
            self.assertEqual(gmail_accounts.resolve_account("account1"), "account1@example.com")
            self.assertEqual(gmail_accounts.resolve_account("ACCOUNT1@example.com"), "account1@example.com")
            self.assertEqual(gmail_accounts.token_env_for("account3"), "GMAIL_REFRESH_ACCOUNT3")

    def test_env_json_overrides_accounts(self):
        raw = json.dumps([
            {"alias": "a", "email": "a@example.org", "token_env": "RT_A", "short_tag": "aa"},
            {"alias": "b", "email": "b@example.org", "token_env": "RT_B"},
        ])
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": raw, "RT_B": "token-b"}, clear=True):
            accounts = gmail_accounts.get_accounts()
            self.assertEqual([a.alias for a in accounts], ["a", "b"])
            self.assertEqual(gmail_accounts.resolve_account("a"), "a@example.org")
            self.assertEqual(gmail_accounts.short_tag_for("b"), "b")
            self.assertEqual(gmail_accounts.tokens_by_email(), {"b@example.org": "token-b"})

    def test_invalid_json_falls_back_to_neutral_defaults(self):
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": "not-json"}, clear=True):
            self.assertEqual(gmail_accounts.get_accounts()[0].email, "account1@example.com")

    def test_per_account_email_env(self):
        with patch.dict(os.environ, {"GMAIL_EMAIL_ACCOUNT1": "custom@example.net"}, clear=True):
            self.assertEqual(gmail_accounts.resolve_account("account1"), "custom@example.net")

    def test_missing_gmail_accounts_warns_once(self):
        """IME-345: warning di avvio (una sola volta) se GMAIL_ACCOUNTS manca."""
        import contextlib
        import io

        gmail_accounts._warned_missing_accounts = False
        buffer = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stderr(buffer):
            gmail_accounts.get_accounts()
            gmail_accounts.get_accounts()
        self.assertEqual(buffer.getvalue().count("GMAIL_ACCOUNTS non impostata"), 1)

    def test_no_warning_when_gmail_accounts_is_set(self):
        import contextlib
        import io

        gmail_accounts._warned_missing_accounts = False
        raw = json.dumps([{"alias": "a", "email": "a@example.org", "token_env": "RT_A"}])
        buffer = io.StringIO()
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": raw}, clear=True), contextlib.redirect_stderr(buffer):
            gmail_accounts.get_accounts()
        self.assertNotIn("GMAIL_ACCOUNTS non impostata", buffer.getvalue())

    def test_legacy_aliases_resolve_when_secret_uses_legacy_keys(self):
        # IME-382: secret produzione con alias storici (i1/i2/sp/ip) deve risolvere
        # anche le chiamate con alias canonici account1..4 usate dal codice.
        raw = json.dumps([
            {"alias": "i1", "email": "i1@example.org", "token_env": "T1", "short_tag": "im"},
            {"alias": "i2", "email": "i2@example.org", "token_env": "T2", "short_tag": "spag"},
            {"alias": "sp", "email": "sp@example.org", "token_env": "T3", "short_tag": "channel_a"},
            {"alias": "ip", "email": "ip@example.org", "token_env": "T4", "short_tag": "itph"},
        ])
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": raw}, clear=True):
            self.assertEqual(gmail_accounts.resolve_account("account3"), "sp@example.org")
            self.assertEqual(gmail_accounts.resolve_account("account4"), "ip@example.org")
            self.assertEqual(gmail_accounts.resolve_account("account1"), "i1@example.org")
            self.assertEqual(gmail_accounts.resolve_account("sp"), "sp@example.org")
            self.assertEqual(gmail_accounts.token_env_for("account4"), "T4")

    def test_canonical_config_resolves_legacy_lookup(self):
        raw = json.dumps([
            {"alias": "account3", "email": "a3@example.org", "token_env": "T3", "short_tag": "a3"},
        ])
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": raw}, clear=True):
            # alias legacy in input deve risolvere record canonico
            self.assertEqual(gmail_accounts.resolve_account("sp"), "a3@example.org")
            self.assertEqual(gmail_accounts.resolve_account("gmail_sp"), "a3@example.org")

    def test_invalid_json_warns_specific_not_missing(self):
        import contextlib
        import io

        gmail_accounts._warned_missing_accounts = False
        gmail_accounts._warned_invalid_accounts = False
        buffer = io.StringIO()
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": "not-json"}, clear=True), contextlib.redirect_stderr(buffer):
            gmail_accounts.get_accounts()
        out = buffer.getvalue()
        self.assertIn("non è JSON valido", out)
        self.assertNotIn("GMAIL_ACCOUNTS non impostata", out)


if __name__ == "__main__":
    unittest.main()
