import html
import json
import time
from google.genai import types
from typing import Literal
import ai_config
import prompt_registry
from ai.retry import call_with_retry
from ai.safety import sanitize_untrusted_draft_reply, wrap_untrusted_text
from core_utils import atomic_write_json
from pydantic import BaseModel
from release_links import find_press_kit_for_track
from state_paths import state_path


class CuratorReplyAnalysis(BaseModel):
    outcome: Literal["positive_added", "needs_assets", "paid_pitch_scam", "rejected", "other"]
    summary_it: str
    should_reply: bool
    reply_body: str


class FollowupDraft(BaseModel):
    subject: str
    body: str


CURATOR_BLACKLIST_FILE = state_path("curator_blacklist.json")


def _load_blacklist(path: str = CURATOR_BLACKLIST_FILE) -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception:
        return []


def _save_blacklist(items: list[dict], path: str = CURATOR_BLACKLIST_FILE) -> None:
    atomic_write_json(path, items)


def get_blacklisted_curator_emails(path: str = CURATOR_BLACKLIST_FILE) -> set[str]:
    return {
        str(item.get("email") or item.get("to_email") or "").strip().lower()
        for item in _load_blacklist(path)
        if isinstance(item, dict) and str(item.get("email") or item.get("to_email") or "").strip()
    }


def add_to_curator_blacklist(email_addr: str, curator_name: str = "", playlist_name: str = "", reason: str = "", artist: str = "", title: str = "", path: str = CURATOR_BLACKLIST_FILE) -> bool:
    addr = str(email_addr or "").strip().lower()
    if not addr:
        return False
    items = _load_blacklist(path)
    for existing in items:
        if isinstance(existing, dict) and str(existing.get("email") or existing.get("to_email") or "").strip().lower() == addr:
            return False
    items.append({
        "email": addr,
        "curator_name": str(curator_name or "").strip(),
        "playlist_name": str(playlist_name or "").strip(),
        "reason": str(reason or "Richiesta pagamento / pay-to-play")[:200],
        "artist": str(artist or "").strip(),
        "title": str(title or "").strip(),
        "blacklisted_at": int(time.time()),
    })
    _save_blacklist(items, path)
    return True


OUTCOME_BADGE = {
    "positive_added": "🎉 AGGIUNTO IN PLAYLIST / POSITIVO",
    "needs_assets": "📦 RICHIESTA FILE / INFO",
    "paid_pitch_scam": "⚠️ PAY-TO-PLAY / RISCHIO BOT",
    "rejected": "❌ RIFIUTATO",
    "other": "💬 RISPOSTA GENERICA",
}



def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    return call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        error_message="CRM Gemini fallito dopo {retries} tentativi: {error}",
    )


def process_curator_replies(
    all_emails,
    curators_history,
    pending_emails,
    genai_client,
    model_name,
    send_telegram_fn,
    usage_tracker=None,
):
    """Incrocia le email non lette con i curatori già contattati, classifica l'esito e propone una risposta su Telegram."""
    known_curators = {}
    for c in curators_history:
        addr = str(c.get("to_email", "")).strip().lower()
        if addr:
            known_curators[addr] = c

    already_handled_msg_ids = {
        m.get("source_reply_msg_id") for m in pending_emails if m.get("source_reply_msg_id")
    }
    sent_by_curator = {}
    for m in pending_emails:
        if m.get("status") == "sent" and m.get("kind", "pitch") == "pitch":
            sent_by_curator[str(m.get("to_email", "")).strip().lower()] = m

    changed = False
    ts = int(time.time())
    counter = 0

    for e in all_emails:
        sender = str(e.get("sender_email", "")).strip().lower()
        if not sender or sender not in known_curators:
            continue
        if e.get("message_id") in already_handled_msg_ids:
            continue

        curator_rec = known_curators[sender]
        orig_pitch = sent_by_curator.get(sender, {})
        artist = orig_pitch.get("artist") or curator_rec.get("artist", "spim ai project")
        title = orig_pitch.get("title") or curator_rec.get("title", "")
        sender_account = orig_pitch.get("sender_account") or (
            "itphonk0@gmail.com" if "itphonk" in artist.lower() else "spimaiproject@gmail.com"
        )

        prompt = f"""
Sei il manager discografico di {artist}. Un curatore Spotify a cui avevamo inviato un pitch ha risposto via email.

CONTESTO PITCH ORIGINALE:
- Curatore: {curator_rec.get('curator_name', sender)} ({sender})
- Playlist: {curator_rec.get('playlist_name', '')}
- Brano: {title} ({artist})

EMAIL RICEVUTA DAL CURATORE:
{wrap_untrusted_text("untrusted_email", f"Oggetto: {e.get('subject', '')}\nTesto:\n{e.get('body', e.get('snippet', ''))}", max_chars=1700)}

Compito:
1. Classifica "outcome" con UNO di questi valori esatti:
   - "positive_added": brano accettato, aggiunto in playlist o interesse concreto gratuito
   - "needs_assets": chiede WAV, link, bio o informazioni aggiuntive
   - "paid_pitch_scam": chiede soldi per placement garantiti / pacchetti promo a pagamento (payola/rischio bot)
   - "rejected": rifiuto cortese o non adatto alla playlist
   - "other": risposta automatica o altro
2. Scrivi "summary_it" (1-2 frasi chiare in italiano su cosa ha scritto).
3. Imposta "should_reply": true se conviene rispondere (positive_added, needs_assets), false se è pay-to-play/auto-reply/rifiuto definitivo.
4. Scrivi comunque una bozza "reply_body" breve e professionale in inglese firmata "Imerio ({artist})" (se paid_pitch_scam, un rifiuto educato di 2 righe; se positive_added, un ringraziamento breve).
"""
        triage_model = ai_config.LITE_MODEL
        resp = _call_with_retry(lambda: ai_config.smart_generate_content(genai_client, 
            model=triage_model,
            contents=prompt,
            config=ai_config.build_genai_config(
                system_instruction=prompt_registry.compose_system_prompt("curator_crm.reply_analysis", model_id=triage_model),
                response_schema=CuratorReplyAnalysis,
                temperature=0.1,
                thinking_budget=0,
            ),
            fallback_model=model_name,
            task_kind="triage",
        ))
        if usage_tracker is not None:
            usage_tracker.record_response(ai_config.resolve_used_model(resp, model_name), resp, extra_kind="text")
        analysis: CuratorReplyAnalysis = resp.parsed
        if not analysis:
            continue
        press_kit = find_press_kit_for_track(title, artist) if analysis.outcome == "needs_assets" else None
        press_kit_url = (press_kit or {}).get("drive_url", "")
        allowed_urls = [orig_pitch.get("spotify_url", ""), curator_rec.get("spotify_url", ""), press_kit_url]
        safe_body, body_flags = sanitize_untrusted_draft_reply(analysis.reply_body, allowed_urls=allowed_urls)
        if body_flags:
            print(f"[CRM Safety] Rimossi elementi non fidati dalla bozza per {sender}: {body_flags}")
        if press_kit_url and press_kit_url not in safe_body:
            safe_body = f"{safe_body}\n\nPress Kit (WAV/MP3 + Cover Art): {press_kit_url}".strip()
        if safe_body != analysis.reply_body:
            analysis = analysis.model_copy(update={"reply_body": safe_body})

        # Aggiorna l'esito reale in curators_history.json per il Meta-Optimizer
        curator_rec["reply_outcome"] = analysis.outcome
        curator_rec["replied_at"] = ts
        if orig_pitch:
            orig_pitch["replied"] = True
            orig_pitch["reply_outcome"] = analysis.outcome
        if analysis.outcome == "paid_pitch_scam":
            curator_rec["blacklisted"] = True
            added_bl = add_to_curator_blacklist(
                email_addr=sender,
                curator_name=curator_rec.get("curator_name", sender),
                playlist_name=curator_rec.get("playlist_name", ""),
                reason=analysis.summary_it or "Richiesta pagamento / pay-to-play",
                artist=artist,
                title=title,
            )
            if added_bl:
                print(f"[CRM Blacklist] Aggiunto {sender} a {CURATOR_BLACKLIST_FILE} (pay-to-play).")
        changed = True

        badge = OUTCOME_BADGE.get(analysis.outcome, "💬 RISPOSTA CURATORE")
        counter += 1
        reply_id = f"r_{ts}_{counter}"

        orig_subj = e.get("subject", "")
        reply_subj = orig_subj if orig_subj.lower().startswith("re:") else f"Re: {orig_subj}"

        reply_record = {
            "id": reply_id,
            "kind": "reply",
            "status": "pending",
            "timestamp": ts,
            "source_reply_msg_id": e.get("message_id", ""),
            "sender_account": sender_account,
            "source_account": e.get("account", sender_account),
            "artist": artist,
            "title": title,
            "curator_name": curator_rec.get("curator_name", sender),
            "playlist_name": curator_rec.get("playlist_name", ""),
            "to_email": sender,
            "subject": reply_subj,
            "body": analysis.reply_body.strip(),
            "gmail_thread_id": e.get("thread_id", ""),
            "in_reply_to": e.get("rfc_message_id", ""),
            "promo_card": None,
        }
        pending_emails.append(reply_record)

        gmail_line = f'🔗 <a href="{html.escape(e["gmail_url"], quote=True)}">Apri email in Gmail</a>\n' if e.get("gmail_url") else ""
        if press_kit_url:
            gmail_line += f'📁 <a href="{html.escape(press_kit_url, quote=True)}">Press Kit allegato automaticamente</a>\n' 
        msg = (
            f"🔔 <b>RISPOSTA CURATORE — {badge}</b>\n"
            f"{gmail_line}"
            f"👤 <b>Da:</b> {html.escape(reply_record['curator_name'])} (<code>{html.escape(sender)}</code>)\n"
            f"🎵 <b>Brano:</b> {html.escape(title)} ({html.escape(artist)})\n"
            f"📝 <b>Sintesi:</b> {html.escape(analysis.summary_it)}\n\n"
            f"<b>Bozza risposta pronta (da <code>{html.escape(sender_account)}</code>):</b>\n"
            f"{html.escape(reply_record['body'])}"
        )
        kb = {
            "inline_keyboard": [[
                {"text": "📤 Invia Risposta", "callback_data": f"mail_send:{reply_id}"},
                {"text": "🗑️ Ignora", "callback_data": f"mail_trash:{reply_id}"},
            ]]
        }
        send_telegram_fn(msg, reply_markup=kb)

    return changed


def propose_7day_followups(
    pending_emails,
    curators_history,
    genai_client,
    model_name,
    send_telegram_fn,
    max_per_run=3,
    usage_tracker=None,
):
    """Propone al massimo 1 follow-up educato su Telegram per i pitch inviati da 7-14 giorni senza risposta."""
    now = int(time.time())
    min_age = 7 * 86400
    max_age = 14 * 86400

    replied_addrs = {
        str(c.get("to_email", "")).strip().lower()
        for c in curators_history
        if c.get("reply_outcome")
    }

    changed = False
    proposed = 0

    for item in list(pending_emails):
        if proposed >= max_per_run:
            break
        if item.get("kind", "pitch") != "pitch" or item.get("status") != "sent":
            continue
        if item.get("replied") or item.get("followup_proposed"):
            continue

        sent_at = int(item.get("sent_at") or item.get("timestamp") or 0)
        age = now - sent_at
        if not (min_age <= age <= max_age):
            continue

        to_email = str(item.get("to_email", "")).strip().lower()
        if to_email in replied_addrs or to_email in get_blacklisted_curator_emails():
            item["replied"] = True
            changed = True
            continue

        prompt = f"""
Scrivi un follow-up educato e brevissimo (max 4 righe in inglese) per un curatore Spotify che non ha ancora risposto al pitch inviato 7 giorni fa.
- Curatore: {item.get('curator_name', '')}
- Playlist: {item.get('playlist_name', '')}
- Artista: {item.get('artist', '')}
- Brano: {item.get('title', '')}
- Link Spotify: {item.get('spotify_url', '')}
- Oggetto originale: {item.get('subject', '')}

Tono leggero, zero pressione, NON reincollare il pitch originale (includi solo il link Spotify), firma "Imerio ({item.get('artist', '')})".
"""
        resp = _call_with_retry(lambda: ai_config.smart_generate_content(genai_client, 
            model=model_name,
            contents=prompt,
            config=ai_config.build_genai_config(
                system_instruction=prompt_registry.compose_system_prompt("curator_crm.followup", model_id=model_name),
                response_schema=FollowupDraft,
                temperature=0.35,
                thinking_budget=0,
            ),
        ))
        if usage_tracker is not None:
            usage_tracker.record_response(ai_config.resolve_used_model(resp, model_name), resp, extra_kind="text")
        draft: FollowupDraft = resp.parsed
        if not draft:
            continue

        item["followup_proposed"] = True
        proposed += 1
        changed = True

        fu_id = f"f_{now}_{proposed}"
        fu_subj = draft.subject.strip()
        if not fu_subj.lower().startswith("re:") and item.get("subject"):
            fu_subj = f"Re: {item['subject']}"

        fu_record = {
            "id": fu_id,
            "kind": "followup",
            "status": "pending",
            "timestamp": now,
            "parent_mail_id": item.get("id", ""),
            "sender_account": str(item.get("sender_account") or ""),
            "source_account": str(item.get("source_account") or item.get("sender_account") or ""),
            "artist": str(item.get("artist") or ""),
            "title": str(item.get("title") or ""),
            "curator_name": str(item.get("curator_name") or ""),
            "playlist_name": str(item.get("playlist_name") or ""),
            "to_email": to_email,
            "subject": fu_subj,
            "body": draft.body.strip(),
            "gmail_thread_id": item.get("gmail_thread_id", ""),
            "in_reply_to": item.get("rfc_message_id", ""),
            "promo_card": None,
        }
        pending_emails.append(fu_record)

        msg = (
            f"⏰ <b>Follow-up a 7 giorni ({html.escape(fu_record['artist'])})</b>\n"
            f"📤 <b>Da:</b> <code>{html.escape(fu_record['sender_account'])}</code>\n"
            f"👤 <b>A:</b> {html.escape(fu_record['curator_name'])} (<code>{html.escape(to_email)}</code>)\n"
            f"🎵 <b>Brano:</b> {html.escape(fu_record['title'])}\n\n"
            f"<b>Oggetto:</b> {html.escape(fu_record['subject'])}\n\n"
            f"{html.escape(fu_record['body'])}"
        )
        kb = {
            "inline_keyboard": [[
                {"text": "📤 Invia Follow-up", "callback_data": f"mail_send:{fu_id}"},
                {"text": "🗑️ Salta", "callback_data": f"mail_trash:{fu_id}"},
            ]]
        }
        send_telegram_fn(msg, reply_markup=kb)

    return changed
