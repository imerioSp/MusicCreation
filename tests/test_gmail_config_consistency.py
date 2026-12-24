"""IME-343: coerenza tra ``gmail_accounts.py`` e ``vercel_bot/api/gmail_config.py``.

I due moduli replicano la stessa lettura di ``GMAIL_ACCOUNTS`` (uno per la
radice del repo, uno per il deployment Vercel che non può importare dalla
radice). Questo test verifica che, con lo stesso ambiente, producano gli
stessi account: se le due implementazioni divergono, fallisce.
"""

import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

import gmail_accounts
from tests.support._test_env import ensure_vercel_bot_on_path

ensure_vercel_bot_on_path()

from api import gmail_config  # noqa: E402  (dopo ensure_vercel_bot_on_path)


def _fields(accounts):
    """Confronta solo i dati: le dataclass dei due moduli sono classi diverse."""
    return [(a.alias, a.email, a.token_env, a.short_tag) for a in accounts]


class TestGmailConfigConsistency(unittest.TestCase):
    def assertSameAccounts(self, env):
        with patch.dict(os.environ, env, clear=True):
            with contextlib.redirect_stderr(io.StringIO()):
                root = gmail_accounts.get_accounts()
                vercel = gmail_config.get_accounts()
        self.assertEqual(_fields(root), _fields(vercel))

    def test_neutral_defaults_are_identical(self):
        self.assertSameAccounts({})

    def test_gmail_accounts_json_is_read_identically(self):
        raw = json.dumps([
            {"alias": "a", "email": "a@example.org", "token_env": "RT_A", "short_tag": "aa"},
            {"alias": "b", "email": "b@example.org", "token_env": "RT_B"},
        ])
        self.assertSameAccounts({"GMAIL_ACCOUNTS": raw})

    def test_invalid_json_falls_back_identically(self):
        self.assertSameAccounts({"GMAIL_ACCOUNTS": "not-json"})

    def test_invalid_entries_are_skipped_identically(self):
        raw = json.dumps([
            {"alias": "ok", "email": "ok@example.org", "token_env": "RT_OK"},
            {"alias": "", "email": "no-alias@example.org", "token_env": "RT_X"},
            {"alias": "no-email", "email": "senza-chiocciola", "token_env": "RT_Y"},
        ])
        self.assertSameAccounts({"GMAIL_ACCOUNTS": raw})

    def test_per_account_env_override_is_read_identically(self):
        self.assertSameAccounts({"GMAIL_EMAIL_ACCOUNT1": "custom@example.net"})

    def test_defaults_contain_no_personal_identifiers(self):
        """IME-344: i default non devono contenere nomi o alias personali."""
        personal = ("author", "author", "im91", "spag", "channel_a", "itph")
        with patch.dict(os.environ, {}, clear=True):
            for module in (gmail_accounts, gmail_config):
                for acc in module.get_accounts():
                    blob = f"{acc.alias} {acc.email} {acc.token_env} {acc.short_tag}".lower()
                    for word in personal:
                        self.assertNotIn(word, blob, f"{module.__name__}: {blob}")

    def test_legacy_alias_secret_resolves_consistently(self):
        # IME-382: secret con alias storici deve produrre stessi account e lookup coerente.
        raw = json.dumps([
            {"alias": "i1", "email": "i1@example.org", "token_env": "RT_I1", "short_tag": "im"},
            {"alias": "sp", "email": "sp@example.org", "token_env": "RT_SP", "short_tag": "channel_a"},
        ])
        self.assertSameAccounts({"GMAIL_ACCOUNTS": raw})
        with patch.dict(os.environ, {"GMAIL_ACCOUNTS": raw}, clear=True):
            self.assertEqual(gmail_accounts.resolve_account("account3"), "sp@example.org")
            self.assertEqual(gmail_accounts.resolve_account("account1"), "i1@example.org")
            self.assertIn("gmail_i1", gmail_config.build_alias_map())
            self.assertIn("gmail_account3", gmail_config.build_alias_map())


if __name__ == "__main__":
    unittest.main()
