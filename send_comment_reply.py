import html
import os
from datetime import datetime, timezone

import notify_buffer as nb
from core_utils import send_telegram_resilient
from state_paths import state_path
import yt_audit_common as yac

REPLY_ID = os.environ.get("REPLY_ID", "").strip()
PENDING_REPLIES_FILE = state_path("pending_comment_replies.json")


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
    active_token = tok_itphonk if rec.get("channel") == "itphonk" else tok_spim
    if not active_token:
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
    with nb.use_buffer_token(active_token):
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

    send_telegram_resilient(
        f"✅ <b>Risposta inviata su {html.escape(dest)}!</b>\n"
        f"👤 <b>A:</b> {html.escape(target.get('author', ''))}\n"
        f"💬 <code>{html.escape(target.get('reply_text', ''))}</code>",
        log_prefix="CommentReply",
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        send_telegram_resilient(
            f"❌ <b>Errore invio risposta ({html.escape(REPLY_ID)}):</b>\n<code>{html.escape(str(e)[:280])}</code>",
            log_prefix="CommentReply",
        )
        raise
