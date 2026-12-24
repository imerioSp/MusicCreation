"""Configurazione Gmail locale al deployment Vercel (root ``vercel_bot/``).

Questo modulo replica la sola lettura delle variabili usate dal webhook:
``GMAIL_ACCOUNTS`` (JSON) oppure ``GMAIL_EMAIL_<ALIAS>``. La radice del repo
non è inclusa nel deployment Vercel, quindi non si può importare
``gmail_accounts.py`` da lì. Tenere questo file allineato al formato di
``gmail_accounts.py``.

Formato JSON::

    [{"alias": "account1", "email": "account1@example.com",
      "token_env": "GMAIL_REFRESH_ACCOUNT1", "short_tag": "a1"}]
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

GMAIL_ACCOUNTS_ENV = "GMAIL_ACCOUNTS"


@dataclass(frozen=True)
class GmailAccount:
    """Account Gmail logico del webhook Vercel."""

    alias: str
    email: str
    token_env: str
    short_tag: str


_DEFAULT_ACCOUNTS = (
    GmailAccount("account1", "account1@example.com", "GMAIL_REFRESH_ACCOUNT1", "a1"),
    GmailAccount("account2", "account2@example.com", "GMAIL_REFRESH_ACCOUNT2", "a2"),
    GmailAccount("account3", "account3@example.com", "GMAIL_REFRESH_ACCOUNT3", "a3"),
    GmailAccount("account4", "account4@example.com", "GMAIL_REFRESH_ACCOUNT4", "a4"),
)

# Compatibilità alias storici <-> canonici (IME-382), stesso mapping di gmail_accounts.py.
_LEGACY_ALIAS_TO_CANONICAL = {
    "i1": "account1",
    "i2": "account2",
    "sp": "account3",
    "ip": "account4",
}
_CANONICAL_TO_LEGACY = {v: k for k, v in _LEGACY_ALIAS_TO_CANONICAL.items()}

_warned_missing_accounts = False
_warned_invalid_accounts = False


def _warn_missing_accounts() -> None:
    """Avvisa una sola volta per processo che GMAIL_ACCOUNTS non è impostata."""
    global _warned_missing_accounts
    if _warned_missing_accounts:
        return
    _warned_missing_accounts = True
    print(
        "[!] GMAIL_ACCOUNTS non impostata: uso i placeholder neutri account1..4@example.com. "
        "In produzione configura GMAIL_ACCOUNTS per allineare identità e refresh token.",
        file=sys.stderr,
    )


def _warn_invalid_accounts(detail: str) -> None:
    """Avvisa una sola volta per processo che GMAIL_ACCOUNTS è impostata ma non usabile."""
    global _warned_invalid_accounts
    if _warned_invalid_accounts:
        return
    _warned_invalid_accounts = True
    print(
        f"[!] {detail} Uso i default neutri account1..4@example.com. "
        "Correggi GMAIL_ACCOUNTS per allineare identità e refresh token.",
        file=sys.stderr,
    )


def _clean(value) -> str:
    return str(value or "").strip()


def get_accounts() -> tuple[GmailAccount, ...]:
    """Legge gli account da GMAIL_ACCOUNTS o dalle variabili per singolo account."""
    raw = _clean(os.environ.get(GMAIL_ACCOUNTS_ENV))
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
            _warn_invalid_accounts("GMAIL_ACCOUNTS non è JSON valido.")
        if parsed is not None and not isinstance(parsed, list):
            _warn_invalid_accounts("GMAIL_ACCOUNTS deve essere una lista JSON.")
        if isinstance(parsed, list):
            accounts = []
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                alias = _clean(item.get("alias"))
                email = _clean(item.get("email"))
                token_env = _clean(item.get("token_env"))
                if alias and "@" in email and token_env:
                    accounts.append(GmailAccount(alias, email, token_env, _clean(item.get("short_tag")) or alias))
            if accounts:
                if len(accounts) != len([i for i in parsed if isinstance(i, dict)]):
                    print(
                        f"[!] GMAIL_ACCOUNTS: {len([i for i in parsed if isinstance(i, dict)]) - len(accounts)} voci ignorate (alias/email/token_env mancanti).",
                        file=sys.stderr,
                    )
                return tuple(accounts)
            _warn_invalid_accounts("GMAIL_ACCOUNTS è impostata ma senza voci valide.")
        # impostata ma non utilizzabile: fallback ai default senza dire "non impostata"
    else:
        _warn_missing_accounts()

    accounts = []
    for default in _DEFAULT_ACCOUNTS:
        key = default.alias.upper()
        accounts.append(
            GmailAccount(
                default.alias,
                _clean(os.environ.get(f"GMAIL_EMAIL_{key}")) or default.email,
                _clean(os.environ.get(f"GMAIL_TOKEN_ENV_{key}")) or default.token_env,
                _clean(os.environ.get(f"GMAIL_SHORT_TAG_{key}")) or default.short_tag,
            )
        )
    return tuple(accounts)


def build_targets() -> dict[str, dict[str, str]]:
    """Mappa chiave OAuth (``gmail_<alias>``) -> metadati dell'account."""
    return {
        f"gmail_{acc.alias}": {"alias": acc.alias, "email": acc.email, "secret": acc.token_env}
        for acc in get_accounts()
    }


def _alias_candidates(raw: str) -> set[str]:
    candidates = {raw}
    canonical = _LEGACY_ALIAS_TO_CANONICAL.get(raw)
    if canonical:
        candidates.add(canonical)
    legacy = _CANONICAL_TO_LEGACY.get(raw)
    if legacy:
        candidates.add(legacy)
    if raw.startswith("gmail_"):
        tail = raw[6:]
        if tail:
            candidates |= _alias_candidates(tail)
    return candidates


def build_alias_map(accounts: tuple[GmailAccount, ...] | None = None) -> dict[str, str]:
    """Mappa alias, tag, email e local-part verso la chiave OAuth ``gmail_<alias>``."""
    mapping: dict[str, str] = {}
    for acc in accounts or get_accounts():
        key = f"gmail_{acc.alias}"
        for alias in (acc.alias, key, acc.short_tag, acc.email, acc.email.split("@")[0]):
            for candidate in _alias_candidates(str(alias).lower()):
                mapping[candidate] = key
                if not candidate.startswith("gmail_"):
                    mapping[f"gmail_{candidate}"] = key
    return mapping
