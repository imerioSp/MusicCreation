import base64
import html
import json
import os
import urllib.parse
from email.message import EmailMessage
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

UNSUB_ID = os.environ.get("UNSUB_ID", "").strip()
CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

TOKENS = {
    "imerio91@gmail.com": os.environ.get("GMAIL_REFRESH_IMERIO91", ""),
    "imerio.spagnuolo@gmail.com": os.environ.get("GMAIL_REFRESH_SPAGNUOLO", ""),
    "spimaiproject@gmail.com": os.environ.get("GMAIL_REFRESH_SPIM", ""),
    "itphonk0@gmail.com": os.environ.get("GMAIL_REFRESH_ITPHONK", ""),
}

PENDING_UNSUBS_FILE = "pending_unsubscribes.json"


def get_gmail_service(account):
    token = TOKENS.get(account)
    if not token:
        raise ValueError(f"Refresh token mancante per {account}")
    creds = Credentials(
        token=None,
        refresh_token=token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=[
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        ],
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def notify_telegram(text):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text[:3900], "parse_mode": "HTML", "disable_web_page_preview": True}
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)
    if getattr(r, "status_code", 200) == 400:
        payload.pop("parse_mode", None)
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json=payload, timeout=15)


def send_mailto_unsubscribe(account, mailto_uri):
    parsed = urllib.parse.urlparse(mailto_uri)
    to_addr = urllib.parse.unquote(parsed.path).strip()
    if "@" not in to_addr:
        raise ValueError(f"Indirizzo mailto non valido: {mailto_uri}")
    qs = urllib.parse.parse_qs(parsed.query)
    subject = qs.get("subject", ["Unsubscribe"])[0]
    body = qs.get("body", ["Please unsubscribe me from this mailing list."])[0]

    msg = EmailMessage()
    msg["From"] = account
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)

    svc = get_gmail_service(account)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    svc.users().messages().send(userId="me", body={"raw": raw}).execute()


def main():
    with open(PENDING_UNSUBS_FILE, "r", encoding="utf-8") as f:
        items = json.load(f)

    target = next((u for u in items if u.get("id") == UNSUB_ID), None)
    if not target:
        raise ValueError(f"Disiscrizione {UNSUB_ID} non trovata.")
    if target.get("status") in ("unsubscribed", "manual_link_sent"):
        print(f"Disiscrizione {UNSUB_ID} già completata.")
        return
    if target.get("status") != "approved":
        raise ValueError(f"Disiscrizione {UNSUB_ID} non approvata (stato: {target.get('status')}), annullata.")

    name = target.get("sender_name") or target.get("sender_email", "")
    url = target.get("unsubscribe_url", "")
    mailto = target.get("unsubscribe_mailto", "")
    one_click = bool(target.get("one_click"))

    done = False
    method_used = ""

    # 1. RFC 8058 One-Click POST (metodo più pulito e affidabile)
    if one_click and url:
        try:
            r = requests.post(url, data={"List-Unsubscribe": "One-Click"}, timeout=15)
            if 200 <= r.status_code < 400:
                done = True
                method_used = "One-Click POST automatico"
        except requests.RequestException as req_err:
            print(f"[!] One-Click POST fallito per {UNSUB_ID} ({req_err}), provo fallback.")

    # 2. Fallback mailto: via Gmail API dall'account che ha ricevuto l'email
    if not done and mailto:
        try:
            send_mailto_unsubscribe(target["account"], mailto)
            done = True
            method_used = f"Email di disiscrizione inviata da {target['account']}"
        except Exception as mail_err:
            print(f"[!] Mailto unsubscribe fallito per {UNSUB_ID} ({mail_err}), provo fallback manuale.")
            if not url:
                raise

    # 3. Fallback manuale: invia il link diretto su Telegram (sicuro per siti con captcha/conferma)
    if done:
        target["status"] = "unsubscribed"
        target["unsubscribe_url"] = ""
        target["unsubscribe_mailto"] = ""
        notify_telegram(
            f"🚫 <b>Disiscrizione completata!</b>\n"
            f"🏷️ <b>Servizio:</b> {html.escape(name)} (<code>{html.escape(target['sender_email'])}</code>)\n"
            f"⚙️ <b>Metodo:</b> {html.escape(method_used)}"
        )
    elif url:
        target["status"] = "manual_link_sent"
        target["unsubscribe_url"] = ""
        target["unsubscribe_mailto"] = ""
        notify_telegram(
            f"🔗 <b>Disiscrizione manuale richiesta</b>\n"
            f"🏷️ <b>Servizio:</b> {html.escape(name)}\n"
            f"Questo mittente non supporta la disiscrizione automatica. Tocca il link per confermare:\n{html.escape(url)}"
        )
    else:
        raise RuntimeError("Nessun metodo di disiscrizione disponibile.")

    with open(PENDING_UNSUBS_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        notify_telegram(f"❌ <b>Errore disiscrizione ({html.escape(UNSUB_ID)}):</b>\n<code>{html.escape(str(err)[:300])}</code>")
        raise
