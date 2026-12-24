"""Redazione centralizzata dei dati personali nei log (i log di CI possono essere pubblici)."""
from __future__ import annotations

import os
import re

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"(?i)\b(?:https?://|mailto:)[^\s'\"<>)]+")


def redact(value: object) -> str:
    """Sostituisce indirizzi email e URL (spesso con token personali) con segnaposto."""
    return _EMAIL_RE.sub("<email>", _URL_RE.sub("<url>", str(value)))


def account_label(account: object) -> str:
    """Tag breve dell'account Gmail, mai l'indirizzo."""
    import gmail_accounts

    tag = str(gmail_accounts.short_tag_for(str(account or "")) or "")
    return redact(tag) if tag else "account"


def mask_in_ci(*values: object) -> None:
    """Chiede a GitHub Actions di mascherare i valori nei log successivi."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for value in values:
        text = str(value or "").strip()
        if text and "\n" not in text:
            print(f"::add-mask::{text}", flush=True)
