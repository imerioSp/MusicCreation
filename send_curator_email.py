import base64
import html
import json
import mimetypes
import os
import time
from email.message import EmailMessage
from email.utils import make_msgid
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

MAIL_ID = os.environ["MAIL_ID"].strip()
CLIENT_ID = os.environ["GMAIL_CLIENT_ID"]
CLIENT_SECRET = os.environ["GMAIL_CLIENT_SECRET"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

TOKENS = {
    "imerio91@gmail.com": os.environ.get("GMAIL_REFRESH_IMERIO91", ""),
    "imerio.spagnuolo@gmail.com": os.environ.get("GMAIL_REFRESH_SPAGNUOLO", ""),
    "spimaiproject@gmail.com": os.environ.get("GMAIL_REFRESH_SPIM", ""),
    "itphonk0@gmail.com": os.environ.get("GMAIL_REFRESH_ITPHONK", ""),
}

PENDING_FILE = "pending_emails.json"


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
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )


def main():
    with open(PENDING_FILE, "r", encoding="utf-8") as f:
        pending = json.load(f)

    target = next((m for m in pending if m.get("id") == MAIL_ID), None)
    if not target:
        raise ValueError(f"Email {MAIL_ID} non trovata in {PENDING_FILE}")

    if target.get("status") == "sent":
        print(f"Email {MAIL_ID} già inviata in precedenza.")
        return
    if target.get("status") != "approved":
        raise ValueError(f"Email {MAIL_ID} non approvata (stato: {target.get('status')}), invio annullato.")

    msg = EmailMessage()
    msg["From"] = target["sender_account"]
    msg["To"] = target["to_email"]
    msg["Subject"] = target["subject"]
    rfc_id = make_msgid(domain="gmail.com")
    msg["Message-ID"] = rfc_id

    # Mantiene il thread Gmail originale per risposte e follow-up
    if target.get("in_reply_to"):
        msg["In-Reply-To"] = target["in_reply_to"]
        msg["References"] = target["in_reply_to"]

    msg.set_content(target["body"])

    promo = target.get("promo_card")
    if promo and promo.get("message_id") and promo.get("attachment_id"):
        src_service = get_gmail_service(promo.get("account") or target["source_account"])
        att = src_service.users().messages().attachments().get(
            userId="me",
            messageId=promo["message_id"],
            id=promo["attachment_id"],
        ).execute()
        file_bytes = base64.urlsafe_b64decode(att["data"])
        ctype, _ = mimetypes.guess_type(promo["filename"])
        maintype, subtype = (ctype or "image/jpeg").split("/", 1)
        msg.add_attachment(file_bytes, maintype=maintype, subtype=subtype, filename=promo["filename"])

    sender_service = get_gmail_service(target["sender_account"])
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    send_body = {"raw": raw}
    if target.get("gmail_thread_id"):
        send_body["threadId"] = target["gmail_thread_id"]

    sent_res = sender_service.users().messages().send(userId="me", body=send_body).execute()

    target["status"] = "sent"
    target["sent_at"] = int(time.time())
    target["gmail_message_id"] = sent_res.get("id", "")
    target["gmail_thread_id"] = sent_res.get("threadId", target.get("gmail_thread_id", ""))
    target["rfc_message_id"] = rfc_id

    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        json.dump(pending, f, indent=2, ensure_ascii=False)

    kind_label = {
        "reply": "Risposta curatore inviata!",
        "followup": "Follow-up (7gg) inviato!",
    }.get(target.get("kind", "pitch"), "Email inviata!")

    notify_telegram(
        f"✅ <b>{kind_label}</b>\n"
        f"📤 <b>Da:</b> <code>{html.escape(target['sender_account'])}</code>\n"
        f"👤 <b>A:</b> {html.escape(target['curator_name'])} (<code>{html.escape(target['to_email'])}</code>)\n"
        f"🎵 <b>Brano:</b> {html.escape(target['title'])}"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        notify_telegram(f"❌ <b>Errore invio email ({html.escape(MAIL_ID)}):</b>\n<code>{html.escape(str(err)[:300])}</code>")
        raise
