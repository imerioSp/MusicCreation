"""Invio delle risposte ai commenti."""

import channels
import fcntl
import html
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import notify_buffer as nb
from core_utils import send_telegram_resilient
from state_paths import state_path
import yt_audit_common as yac

REPLY_ID = os.environ.get("REPLY_ID", "").strip()
PENDING_REPLIES_FILE = state_path("pending_comment_replies.json")

# Un claim "sending" più vecchio di così è considerato orfano (run morto) e può essere riacquisito.
CLAIM_TTL_SECONDS = int(os.environ.get("SEND_REPLY_CLAIM_TTL_SECONDS", "900"))
IN_FLIGHT_SEND_STATES = {"sending"}
UNCERTAIN_SEND_STATE = "unknown_sent"


class SendStateUncertain(RuntimeError):
    """Claim scaduto o esito esterno incerto: serve una verifica manuale, non un reinvio."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@contextmanager
def _state_lock():
    """Lock esclusivo sul file di stato: rende atomico il read-claim-write tra processi."""
    lock_path = f"{PENDING_REPLIES_FILE}.lock"
    parent = os.path.dirname(lock_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _request_id() -> str:
    return os.environ.get("GITHUB_RUN_ID", "").strip() or uuid.uuid4().hex


def _load_items() -> list:
    items = yac.load_json(PENDING_REPLIES_FILE, [])
    return items if isinstance(items, list) else []


def _find(items: list, reply_id: str) -> dict | None:
    return next((x for x in items if isinstance(x, dict) and x.get("id") == reply_id), None)


def _claim_reply(reply_id: str, request_id: str) -> dict | None:
    """Prende il claim (send_state=sending + request id) prima di inviare.

    Ritorna lo snapshot da inviare, oppure None se la risposta è già stata inviata.
    Solleva se lo stato non è inviabile o se un altro run ha già il claim attivo.
    """
    with _state_lock():
        items = _load_items()
        target = _find(items, reply_id)
        if not target:
            raise ValueError(f"Risposta {reply_id} non trovata.")
        if target.get("status") == "sent":
            return None
        if target.get("status") != "approved":
            raise ValueError(f"Risposta {reply_id} non approvata (stato: {target.get('status')}), invio annullato.")

        state = str(target.get("send_state") or "").strip().lower()
        if state == UNCERTAIN_SEND_STATE:
            raise SendStateUncertain(
                f"Risposta {reply_id} in stato {UNCERTAIN_SEND_STATE}: l'invio esterno è incerto, "
                "verifica il commento sulla piattaforma prima di forzare un nuovo invio."
            )
        if state in IN_FLIGHT_SEND_STATES:
            requested = _parse_iso(target.get("send_requested_at"))
            age = (datetime.now(timezone.utc) - requested).total_seconds() if requested else None
            if age is None or age < CLAIM_TTL_SECONDS:
                raise RuntimeError(
                    f"Invio già in corso per {reply_id} (request {target.get('send_request_id') or '?'})."
                )
            # Conservativo: un claim scaduto potrebbe aver già inviato il commento.
            # Non lo riacquisiamo in automatico: lo marchiamo per la verifica manuale.
            target["send_state"] = UNCERTAIN_SEND_STATE
            target["send_state_at"] = _now_iso()
            target["send_error"] = "claim 'sending' scaduto: esito dell'invio esterno non verificabile"
            yac.save_json(PENDING_REPLIES_FILE, items)
            raise SendStateUncertain(
                f"Risposta {reply_id}: claim scaduto senza esito salvato, stato portato a {UNCERTAIN_SEND_STATE}. "
                "Verifica il commento sulla piattaforma prima di forzare un nuovo invio."
            )

        now = _now_iso()
        target["send_state"] = "sending"
        target["send_request_id"] = request_id
        target["send_requested_at"] = now
        target["send_state_at"] = now
        yac.save_json(PENDING_REPLIES_FILE, items)
        return dict(target)


def _update_reply(reply_id: str, mutator) -> dict | None:
    """Applica una modifica al singolo record sotto lock e salva subito."""
    with _state_lock():
        items = _load_items()
        target = _find(items, reply_id)
        if not target:
            return None
        mutator(target)
        yac.save_json(PENDING_REPLIES_FILE, items)
        return dict(target)


def send_reply_to_platform(rec: dict) -> str:
    plat = rec.get("platform", "youtube")
    text = str(rec.get("reply_text") or "").strip()
    if not text:
        raise ValueError("Testo risposta vuoto.")
    raw_comment_id = str(rec.get("raw_comment_id") or "").strip()
    if not raw_comment_id:
        raise ValueError(f"Risposta {rec.get('id') or '?'} senza raw_comment_id: impossibile rispondere al commento.")

    if plat == "youtube":
        yt = yac.get_youtube_service(rec.get("channel", "channel_a"))
        if not yt:
            raise RuntimeError("Credenziali YouTube mancanti.")
        yt.comments().insert(
            part="snippet",
            body={
                "snippet": {
                    "parentId": raw_comment_id,
                    "textOriginal": text[:1000],
                }
            },
        ).execute()
        return "YouTube"

    # Instagram / TikTok via Buffer
    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")
    active_token = tok_b if channels.is_b(rec.get("channel")) else tok_a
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
                    "parentCommentId": raw_comment_id,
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
    request_id = _request_id()
    snapshot = _claim_reply(REPLY_ID, request_id)
    if snapshot is None:
        print(f"Risposta {REPLY_ID} gia inviata.")
        return

    try:
        dest = send_reply_to_platform(snapshot)
    except Exception as exc:
        # Il nome della eccezione sparisce alla fine del blocco except: la lambda
        # viene eseguita subito, ma meglio catturare il testo prima.
        err = str(exc)[:280]
        _update_reply(
            REPLY_ID,
            lambda t: t.update(
                send_state="error",
                send_state_at=_now_iso(),
                send_error=err,
            ),
        )
        raise

    def _mark_sent(t: dict) -> None:
        t["status"] = "sent"
        t["send_state"] = "sent"
        t["send_state_at"] = _now_iso()
        t["sent_at"] = _now_iso()
        t.pop("send_error", None)

    if _update_reply(REPLY_ID, _mark_sent) is None:
        print(f"[!] Risposta {REPLY_ID} sparita dallo stato dopo l'invio: stato 'sent' non salvato.")

    send_telegram_resilient(
        f"✅ <b>Risposta inviata su {html.escape(dest)}!</b>\n"
        f"👤 <b>A:</b> {html.escape(snapshot.get('author', ''))}\n"
        f"💬 <code>{html.escape(snapshot.get('reply_text', ''))}</code>",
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
