import html
import os
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ACCOUNT_ALIASES = {
    "i1": "imerio91@gmail.com",
    "i2": "imerio.spagnuolo@gmail.com",
    "sp": "spimaiproject@gmail.com",
    "ip": "itphonk0@gmail.com",
}

ACCOUNT_TOKEN_ENVS = {
    "imerio91@gmail.com": "GMAIL_REFRESH_IMERIO91",
    "imerio.spagnuolo@gmail.com": "GMAIL_REFRESH_SPAGNUOLO",
    "spimaiproject@gmail.com": "GMAIL_REFRESH_SPIM",
    "itphonk0@gmail.com": "GMAIL_REFRESH_ITPHONK",
}


def resolve_account(alias_or_email: str) -> str:
    raw = str(alias_or_email or "").strip().lower()
    return ACCOUNT_ALIASES.get(raw, raw)


def get_gmail_service(account_email: str):
    client_id = os.environ.get("GMAIL_CLIENT_ID") or os.environ.get("YT_CLIENT_ID", "")
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET") or os.environ.get("YT_CLIENT_SECRET", "")
    tok_env = ACCOUNT_TOKEN_ENVS.get(account_email.lower(), "")
    refresh_token = os.environ.get(tok_env, "").strip() if tok_env else ""
    if not all([client_id, client_secret, refresh_token]):
        raise ValueError(f"Credenziali Gmail mancanti per {account_email} ({tok_env or 'account sconosciuto'}).")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def mark_message_as_read(account_alias_or_email: str, message_id: str) -> str:
    account = resolve_account(account_alias_or_email)
    mid = str(message_id or "").strip()
    if not account or not mid:
        raise ValueError("Parametri account_alias o message_id mancanti.")

    svc = get_gmail_service(account)
    svc.users().messages().modify(
        userId="me",
        id=mid,
        body={"removeLabelIds": ["UNREAD"]},
    ).execute()
    return account


def notify_telegram(text: str):
    tok = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat_id:
        return
    requests.post(
        f"https://api.telegram.org/bot{tok}/sendMessage",
        json={"chat_id": chat_id, "text": text[:3900], "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=15,
    )


def main():
    alias = os.environ.get("ACCOUNT_ALIAS", "").strip()
    msg_id = os.environ.get("MESSAGE_ID", "").strip()
    account = mark_message_as_read(alias, msg_id)
    print(f"✅ Messaggio {msg_id} segnato come letto su {account}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        err_str = str(err)
        if "403" in err_str or "insufficient" in err_str.lower() or "scope" in err_str.lower():
            notify_telegram(
                "⚠️ <b>Permesso Gmail mancante per 'Segna come letto'</b>\n"
                "Rigenera i refresh token Gmail con lo scope <code>https://www.googleapis.com/auth/gmail.modify</code>."
            )
        else:
            notify_telegram(
                f"❌ <b>Errore segna come letto:</b>\n<code>{html.escape(err_str[:250])}</code>"
            )
        raise
