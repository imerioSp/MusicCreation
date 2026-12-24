"""Autenticazione delle richieste al webhook."""

import os


def is_authorized(user_id, *, allowed_user_id: str = "") -> bool:
    """Fail-closed: senza ALLOWED_USER_ID configurato nessuno è autorizzato."""
    allowed = str(allowed_user_id or "").strip()
    return bool(allowed) and str(user_id or "") == str(allowed)


def gh_headers(*, github_token: str = "") -> dict:
    tok = os.environ.get("GITHUB_TOKEN") or github_token
    return {
        "Authorization": f"Bearer {tok}",
        "Accept": "application/vnd.github+json",
    }
