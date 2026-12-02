import html
import os
from datetime import datetime, timezone
import requests

import notify_buffer as nb
from state_paths import state_path
import yt_audit_common as yac

REPLY_ID = os.environ.get("REPLY_ID", "").strip()
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
PENDING_REPLIES_FILE = state_path("pending_comment_replies.json")


def notify_tg(text: str):
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=15,
    )


def send_reply_to_platform(rec: dict) -> str:
    plat = rec.get("platform", "youtube")
    text = rec.get("reply_text", "").strip()
    if not text:
        raise ValueError("Testo risposta vuoto.")

    if plat == "youtube":
        yt = yac.get_youtube_service(rec.get("channel", "spim"))
        if not yt:
            raise RuntimeError("Credenziali YouTube mancanti.")
        yt.comments().insert(
            part="snippet",
            body={
                "snippet": {
                    "parentId": rec["raw_comment_id"],
                    "textOriginal": text[:1000],
                }
            },
        ).execute()
        return "YouTube"

    # Instagram / TikTok via Buffer
    tok_spim = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_itphonk = os.environ.get("BUFFER_API_ITPHONK", "").strip()
    nb.BUFFER_API_TOKEN = tok_itphonk if rec.get("channel") == "itphonk" else tok_spim
    if not nb.BUFFER_API_TOKEN:
        raise RuntimeError("Token Buffer mancante.")

    mutation = """
    mutation CreateCommentReply($input: CreateCommentInput!) {
      createComment(input: $input) {
        ... on CommentActionSuccess {
          comment {
            id
          }
        }
        ... on MutationError {
          message
        }
      }
    }
    """
    res = nb.buffer_graphql(
        mutation,
        {
            "input": {
                "postId": rec.get("post_id", ""),
                "parentCommentId": rec.get("raw_comment_id", ""),
                "text": text[:400],
            }
        },
        retries=2,
    )
    err = (res.get("createComment") or {}).get("message")
    if err:
        raise RuntimeError(f"Buffer reply non supportata o errore: {err}")
    return f"Buffer ({plat})"


def main():
    items = yac.load_json(PENDING_REPLIES_FILE, [])
    target = next((x for x in items if x.get("id") == REPLY_ID), None)
    if not target:
        raise ValueError(f"Risposta {REPLY_ID} non trovata.")
    if target.get("status") == "sent":
        print(f"Risposta {REPLY_ID} gia inviata.")
        return
    if target.get("status") != "approved":
        raise ValueError(f"Risposta {REPLY_ID} non approvata (stato: {target.get('status')}), invio annullato.")

    dest = send_reply_to_platform(target)
    target["status"] = "sent"
    target["sent_at"] = datetime.now(timezone.utc).isoformat()
    yac.save_json(PENDING_REPLIES_FILE, items)

    notify_tg(
        f"✅ <b>Risposta inviata su {html.escape(dest)}!</b>\n"
        f"👤 <b>A:</b> {html.escape(target.get('author', ''))}\n"
        f"💬 <code>{html.escape(target.get('reply_text', ''))}</code>"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        notify_tg(f"❌ <b>Errore invio risposta ({html.escape(REPLY_ID)}):</b>\n<code>{html.escape(str(e)[:280])}</code>")
        raise
