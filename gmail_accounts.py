"""Configurazione centralizzata degli account Gmail usati dal progetto.

Gli indirizzi non vivono nel codice: si leggono da ``GMAIL_ACCOUNTS`` (JSON) o,
in fallback, dalle variabili ``GMAIL_EMAIL_<ALIAS>``. I refresh token restano
in variabili d'ambiente separate, indicate da ``token_env``.

Formato di ``GMAIL_ACCOUNTS`` (lista di oggetti)::

    [{"alias": "account1", "email": "account1@example.com",
      "token_env": "GMAIL_REFRESH_ACCOUNT1", "short_tag": "a1"}]

Senza configurazione si usano placeholder neutri: il progetto resta avviabile
e i test non dipendono da indirizzi personali.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

GMAIL_ACCOUNTS_ENV = "GMAIL_ACCOUNTS"


@dataclass(frozen=True)
class GmailAccount:
    """Un account Gmail logico: alias, indirizzo, variabile del token e tag breve."""

    alias: str
    email: str
    token_env: str
    short_tag: str


# Placeholder neutri. Le installazioni reali impostano GMAIL_ACCOUNTS (o le
# singole GMAIL_EMAIL_*) e mantengono i refresh token nelle proprie env.
_DEFAULT_ACCOUNTS: tuple[GmailAccount, ...] = (
    GmailAccount("account1", "account1@example.com", "GMAIL_REFRESH_ACCOUNT1", "a1"),
    GmailAccount("account2", "account2@example.com", "GMAIL_REFRESH_ACCOUNT2", "a2"),
    GmailAccount("account3", "account3@example.com", "GMAIL_REFRESH_ACCOUNT3", "a3"),
    GmailAccount("account4", "account4@example.com", "GMAIL_REFRESH_ACCOUNT4", "a4"),
)

# Compatibilità: mapping alias storici <-> canonici (IME-382).
# Non sono valori di default; servono solo a risolvere lookup quando il secret
# GMAIL_ACCOUNTS usa ancora alias vecchi (i1/i2/sp/ip) o il codice passa alias nuovi.
_LEGACY_ALIAS_TO_CANONICAL = {
    "i1": "account1",
    "i2": "account2",
    "sp": "account3",
    "ip": "account4",
}
_CANONICAL_TO_LEGACY = {v: k for k, v in _LEGACY_ALIAS_TO_CANONICAL.items()}

_warned_missing_accounts = False
_warned_invalid_accounts = False

TOKEN_ENV_ALIASES_ENV = "GMAIL_TOKEN_ENV_ALIASES"


def _token_env_equivalents(name: str) -> tuple[str, ...]:
    """Nomi alternativi della variabile del refresh token, in entrambe le direzioni.

    Di serie: ``GMAIL_REFRESH_ACCOUNTn`` e ``GMAIL_REFRESH_TOKEN_ACCOUNTn``. I nomi
    storici di un'installazione si dichiarano in ``GMAIL_TOKEN_ENV_ALIASES``
    (JSON ``{"NOME_STORICO": "NOME_CANONICO"}``).
    """
    pairs = {f"GMAIL_REFRESH_TOKEN_ACCOUNT{i}": f"GMAIL_REFRESH_ACCOUNT{i}" for i in range(1, 5)}
    raw = _clean(os.environ.get(TOKEN_ENV_ALIASES_ENV))
    if raw:
        try:
            extra = json.loads(raw)
            pairs.update({str(k): str(v) for k, v in extra.items()})
        except (ValueError, AttributeError):
            print("[!] GMAIL_TOKEN_ENV_ALIASES non valido: atteso un oggetto JSON.", file=sys.stderr)
    found = [canonical for legacy, canonical in pairs.items() if legacy == name]
    found += [legacy for legacy, canonical in pairs.items() if canonical == name]
    return tuple(found)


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


def _account_from_mapping(item: dict, fallback: GmailAccount | None = None) -> GmailAccount | None:
    alias = _clean(item.get("alias")) or (fallback.alias if fallback else "")
    email = _clean(item.get("email")) or (fallback.email if fallback else "")
    token_env = _clean(item.get("token_env")) or (fallback.token_env if fallback else "")
    short_tag = _clean(item.get("short_tag")) or alias
    if not alias or "@" not in email or not token_env:
        return None
    return GmailAccount(alias, email, token_env, short_tag)


def get_accounts() -> tuple[GmailAccount, ...]:
    """Restituisce gli account configurati, leggendo l'ambiente a ogni chiamata."""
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
            accounts = tuple(
                acc for acc in (_account_from_mapping(i) for i in parsed if isinstance(i, dict)) if acc
            )
            if accounts:
                if len(accounts) != len(parsed):
                    print(
                        f"[!] GMAIL_ACCOUNTS: {len(parsed) - len(accounts)} voci ignorate (alias/email/token_env mancanti).",
                        file=sys.stderr,
                    )
                return accounts
            _warn_invalid_accounts("GMAIL_ACCOUNTS è impostata ma senza voci valide.")
        # variabile impostata ma non utilizzabile: fallback ai default senza dire "non impostata"
    else:
        _warn_missing_accounts()

    accounts = []
    for default in _DEFAULT_ACCOUNTS:
        key = default.alias.upper()
        email = _clean(os.environ.get(f"GMAIL_EMAIL_{key}")) or default.email
        token_env = _clean(os.environ.get(f"GMAIL_TOKEN_ENV_{key}")) or default.token_env
        short_tag = _clean(os.environ.get(f"GMAIL_SHORT_TAG_{key}")) or default.short_tag
        accounts.append(GmailAccount(default.alias, email, token_env, short_tag))
    return tuple(accounts)


def _alias_candidates(raw: str) -> set[str]:
    """Alias da considerare equivalenti (canonico <-> legacy) per lookup robusto."""
    candidates = {raw}
    canonical = _LEGACY_ALIAS_TO_CANONICAL.get(raw)
    if canonical:
        candidates.add(canonical)
    legacy = _CANONICAL_TO_LEGACY.get(raw)
    if legacy:
        candidates.add(legacy)
    # supporto anche chiave OAuth "gmail_<alias>"
    if raw.startswith("gmail_"):
        tail = raw[6:]
        if tail:
            candidates |= _alias_candidates(tail)
    return candidates


def _find(value: str) -> GmailAccount | None:
    raw = _clean(value).lower()
    if not raw:
        return None
    candidates = _alias_candidates(raw)
    for account in get_accounts():
        account_ids = {account.alias.lower(), account.email.lower(), account.short_tag.lower()}
        # espande anche gli id del record con i loro equivalenti legacy/canonici
        expanded: set[str] = set()
        for aid in account_ids:
            expanded |= _alias_candidates(aid)
        if candidates & expanded:
            return account
    return None


def resolve_account(alias_or_email: str) -> str:
    """Converte alias, tag breve o email nell'indirizzo canonico (lowercase)."""
    account = _find(alias_or_email)
    return account.email.lower() if account else _clean(alias_or_email).lower()


def token_env_for(alias_or_email: str) -> str:
    """Nome della variabile d'ambiente che contiene il refresh token."""
    account = _find(alias_or_email)
    return account.token_env if account else ""


def token_for(alias_or_email: str) -> str:
    """Refresh token dell'account, oppure stringa vuota se non configurato."""
    token_env = token_env_for(alias_or_email)
    if not token_env:
        return ""
    for name in (token_env, *_token_env_equivalents(token_env)):
        value = _clean(os.environ.get(name))
        if value:
            return value
    return ""


def alias_for(alias_or_email: str) -> str:
    """Alias logico dell'account (es. ``i1``)."""
    account = _find(alias_or_email)
    return account.alias if account else _clean(alias_or_email)


def short_tag_for(alias_or_email: str) -> str:
    """Tag breve usato nelle notifiche Telegram."""
    account = _find(alias_or_email)
    return account.short_tag if account else alias_for(alias_or_email)


def tokens_by_email() -> dict[str, str]:
    """Mappa email -> refresh token per gli account con token impostato."""
    return {acc.email.lower(): token_for(acc.email) for acc in get_accounts() if token_for(acc.email)}
