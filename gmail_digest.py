"""Digest Gmail: legge le caselle configurate, estrae email e PDF, prepara proposte e notifiche."""

from log_redaction import account_label, mask_in_ci, redact
from zoneinfo import ZoneInfo
import channels
import base64
import datetime
import email.utils
import html
import json
import os
import socket
import sys
import time
import requests
import ai_config
import gmail_accounts
import prompt_registry
import curator_crm
from core_utils import load_json, save_json
from state_paths import state_path
from scripts import workflow_handoff
from usage_tracker import RunUsageTracker
import subscriptions_tracker
import youtube_spotify_sync
import buffer_spotify_relaunch
import distrokid_releases
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from typing import Literal
from pydantic import BaseModel, Field

from ai.retry import call_with_retry
from ai.safety import wrap_untrusted_text
from gmail.parsing import (
    build_gmail_url,
    collect_unsubscribe_candidates,
    extract_body_and_attachments,
    find_pdf_for_billing_item as _find_pdf_for_billing_item,
    parse_json_text,
    parse_unsubscribe_headers,
)
from gmail.telegram import sanitize_telegram_html, split_telegram_chunks

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET", "").strip()

ACCOUNTS = [(acc.email, gmail_accounts.token_for(acc.email)) for acc in gmail_accounts.get_accounts()]

CURATORS_HISTORY_FILE = state_path("curators_history.json")
PENDING_EMAILS_FILE = state_path("pending_emails.json")
PENDING_UNSUBS_FILE = state_path("pending_unsubscribes.json")
GMAIL_PROMPTS_FILE = state_path("gmail_prompts.json")
SUBSCRIPTIONS_FILE = state_path("subscriptions.json")
HISTORY_FILE = state_path("history.json")
DISTROKID_PROCESSED_FILE = state_path("distrokid_processed.json")
CHECKPOINT_FILE = state_path("gmail_digest_checkpoint.json")
MODEL = ai_config.TEXT_MODEL

client = ai_config.get_genai_client(api_key=GOOGLE_API_KEY) if GOOGLE_API_KEY else None


_USAGE = RunUsageTracker("gmail_digest.py")


def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    return call_with_retry(
        fn,
        retries=retries,
        delays=delays,
        error_message="Chiamata Gemini fallita dopo {retries} tentativi: {error}",
    )


def _load_guideline_items(section, subkey=None) -> list[str]:
    data = load_json(GMAIL_PROMPTS_FILE, {})
    node = data.get(section, [])
    if subkey and isinstance(node, dict):
        node = node.get(subkey, [])
    if not isinstance(node, list):
        return []
    return [str(r).strip() for r in node if str(r).strip()]


def load_prompt_guidelines(section, subkey=None):
    items = _load_guideline_items(section, subkey=subkey)
    if not items:
        return ""
    return "\nLINEE GUIDA APPRESE (applica rigorosamente):\n" + "\n".join(f"- {r}" for r in items) + "\n"


def get_gmail_service(refresh_token):
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=None,
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _fetch_gmail_by_query(account_email, refresh_token, query, max_results=40):
    if not refresh_token:
        return []
    service = get_gmail_service(refresh_token)
    res = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()
    msgs = res.get("messages", [])
    results = []
    for m in msgs:
        full = service.users().messages().get(userId="me", id=m["id"], format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
        body_text, attachments = extract_body_and_attachments(full.get("payload", {}))
        from_raw = headers.get("from", "")
        display_name, sender_addr = email.utils.parseaddr(from_raw)
        results.append({
            "account": account_email,
            "message_id": m["id"],
            "gmail_url": build_gmail_url(account_email, m["id"]),
            "thread_id": full.get("threadId", ""),
            "rfc_message_id": headers.get("message-id", ""),
            "from": from_raw,
            "sender_name": display_name or sender_addr,
            "sender_email": sender_addr.strip().lower(),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "snippet": full.get("snippet", ""),
            "body": body_text[:1800],
            "full_text": body_text[:12000],
            "attachments": attachments,
            "unsubscribe_info": parse_unsubscribe_headers(headers),
        })
    return results



ACCOUNT_TO_ALIAS = {acc.email.lower(): acc.alias for acc in gmail_accounts.get_accounts()}

ACCOUNT_SHORT_TAG = {acc.email.lower(): acc.short_tag for acc in gmail_accounts.get_accounts()}

AUTO_READ_OLDER_THAN_DAYS = int(os.environ.get("GMAIL_AUTO_READ_DAYS", "7"))


def auto_mark_old_unread_as_read(account_email, refresh_token, days=AUTO_READ_OLDER_THAN_DAYS, max_messages=500):
    """Flagga automaticamente come lette tutte le email non lette piu vecchie di `days` giorni."""
    if not refresh_token or int(days) <= 0:
        return 0, False
    try:
        service = get_gmail_service(refresh_token)
        msg_ids = []
        next_page = None
        query = f"is:unread older_than:{int(days)}d"
        while len(msg_ids) < max_messages:
            page_size = min(200, max_messages - len(msg_ids))
            res = service.users().messages().list(
                userId="me", q=query, maxResults=page_size, pageToken=next_page
            ).execute()
            batch = [m["id"] for m in res.get("messages", []) if m.get("id")]
            msg_ids.extend(batch)
            next_page = res.get("nextPageToken")
            if not next_page or not batch:
                break

        if not msg_ids:
            return 0, False

        marked = 0
        for i in range(0, len(msg_ids), 100):
            chunk = msg_ids[i : i + 100]
            service.users().messages().batchModify(
                userId="me",
                body={"ids": chunk, "removeLabelIds": ["UNREAD"]},
            ).execute()
            marked += len(chunk)
        return marked, False
    except Exception as e:
        err_s = str(e)
        perm_err = ("403" in err_s) or ("insufficient" in err_s.lower()) or ("scope" in err_s.lower())
        print(f"[!] Auto-read >{days}gg non riuscito su {account_label(account_email)}: {redact(e)}")
        return 0, perm_err


def build_mark_read_keyboard_batches(all_emails, batch_size=8):
    """Costruisce gruppi di pulsanti inline 'Segna come letto' (1 per email, callback_data <= 64 byte)."""
    rows = []
    seen = set()
    for e in all_emails or []:
        acc = str(e.get("account", "")).strip().lower()
        mid = str(e.get("message_id", "")).strip()
        alias = ACCOUNT_TO_ALIAS.get(acc)
        if not alias or not mid or (alias, mid) in seen:
            continue
        cb = f"gm_read:{alias}:{mid}"
        if len(cb.encode("utf-8")) > 64:
            continue
        seen.add((alias, mid))
        tag = ACCOUNT_SHORT_TAG.get(acc, alias)
        sender = " ".join(str(e.get("sender_name") or e.get("sender_email") or "").split())[:18]
        subj = " ".join(str(e.get("subject") or "(senza oggetto)").split())[:28]
        label = f"📖 [{tag}] {sender}: {subj}" if sender else f"📖 [{tag}] {subj}"
        rows.append([{"text": label[:58], "callback_data": cb}])

    return [rows[i : i + batch_size] for i in range(0, len(rows), batch_size)]


def send_mark_read_buttons(all_emails):
    batches = build_mark_read_keyboard_batches(all_emails, batch_size=8)
    total = sum(len(b) for b in batches)
    if not batches:
        return
    for idx, kb_rows in enumerate(batches, start=1):
        part_lbl = f" ({idx}/{len(batches)})" if len(batches) > 1 else ""
        send_telegram_html(
            f"📖 <b>Segna come lette su Gmail{part_lbl}</b> — tocca una mail per rimuovere <i>Non letta</i> ({total} tot.):",
            reply_markup={"inline_keyboard": kb_rows},
        )


def fetch_unread_last_24h(account_email, refresh_token):
    return _fetch_gmail_by_query(account_email, refresh_token, "is:unread newer_than:1d", max_results=40)


def fetch_recent_distrokid_emails(account_email, refresh_token, days=7):
    """Cerca email DistroKid degli ultimi N giorni (anche gia lette) per non perdere uscite Spotify o Promo Card."""
    return _fetch_gmail_by_query(account_email, refresh_token, f"from:distrokid.com newer_than:{int(days)}d", max_results=25)


def detect_distrokid_spotify(all_emails):
    return distrokid_releases.detect_spotify_releases(all_emails)


def send_telegram_html(text, reply_markup=None):
    chunks = split_telegram_chunks(sanitize_telegram_html(text))
    for idx, chunk in enumerate(chunks):
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup and idx == len(chunks) - 1:
            payload["reply_markup"] = reply_markup
        try:
            _post_telegram_resilient("sendMessage", payload)
        except requests.exceptions.HTTPError:
            payload.pop("parse_mode", None)
            try:
                _post_telegram_resilient("sendMessage", payload)
            except requests.exceptions.RequestException as e:
                print(f"[!] Errore invio Telegram (fallback): {redact(e)}")
        except requests.exceptions.RequestException as e:
            print(f"[!] Errore invio Telegram: {redact(e)}")



class BillingItem(BaseModel):
    account: str
    service: str
    amount_eur: float = 0.0
    frequency: Literal["monthly", "yearly", "quarterly", "weekly", "one_off"] = "one_off"
    next_renewal_date: str = ""
    is_recurring: bool = False
    notes: str = ""


class RecommendedUnsubscribe(BaseModel):
    account: str
    sender_email: str
    reason: str


class DigestResponse(BaseModel):
    digest_html: str
    billing_items: list[BillingItem] = Field(default_factory=list)
    recommended_unsubscribes: list[RecommendedUnsubscribe] = Field(default_factory=list)


# --- SOTTO-PROMPT 1: Triage, Bollette & Candidati Disiscrizione ---
def run_subprompt_1_digest(all_emails, unsub_candidates):
    billing_kw = ("fattur", "bollett", "rinnov", "abbonament", "ricevut", "invoice", "receipt", "€", "eur")
    url_map = {}
    compact = []
    for idx, e in enumerate(all_emails[:80], start=1):
        uid_tok = f"__G{idx}__"
        if e.get("gmail_url"):
            url_map[uid_tok] = e["gmail_url"]
        hay = (e.get("subject", "") + " " + e.get("snippet", "")).lower()
        limit = 1100 if any(k in hay for k in billing_kw) else (
            150 if any(pk in hay for pk in ("black friday", "cyber monday", "% off", "sconto", "promo", "newsletter")) else 420
        )
        compact.append({
            "acc": e["account"],
            "from": e.get("sender_name") or e.get("from", ""),
            "subj": e["subject"][:140],
            "u": uid_tok,
            "txt": (e.get("body") or e.get("snippet") or "")[:limit],
        })
    compact_unsub = [
        {
            "account": c["account"],
            "sender_name": c["sender_name"],
            "sender_email": c["sender_email"],
            "sample_subject": c["sample_subject"],
            "count_24h": c["count_24h"],
        }
        for c in unsub_candidates
    ]
    digest_rule_items = _load_guideline_items("digest_guidelines")
    unsub_rule_items = _load_guideline_items("unsubscribe_guidelines")
    today_iso = datetime.date.today().isoformat()
    emails_block = wrap_untrusted_text(
        "untrusted_emails",
        json.dumps(compact, ensure_ascii=False, separators=(",", ":")),
    )

    prompt = prompt_registry.render_user_prompt(
        "gmail_digest.triage",
        variables={
            "today_iso": today_iso,
            "emails_block": emails_block,
            "unsub_json": json.dumps(compact_unsub, ensure_ascii=False, separators=(",", ":")),
        },
    )
    sys_digest = prompt_registry.compose_system_prompt(
        "gmail_digest.triage",
        variables={"today_iso": today_iso},
        model_id=MODEL,
        include_learned=False,
        extra_rules=digest_rule_items + unsub_rule_items,
    )

    def _call():
        cfg = ai_config.build_genai_config(
            system_instruction=sys_digest,
            response_schema=DigestResponse,
            temperature=0.1,
            thinking_budget=0,
        )
        resp, _used_m = ai_config.generate_with_fallback(
            client,
            ai_config.LITE_MODEL,
            prompt,
            config=cfg,
            fallback_model=MODEL,
            task_kind="triage",
        )
        _USAGE.record_response(_used_m, resp, extra_kind="text")
        out = resp.parsed.model_dump() if resp.parsed is not None else parse_json_text(resp.text, expect_array=False)
        dh = str(out.get("digest_html") or "")
        for tok, real_url in url_map.items():
            dh = dh.replace(tok, real_url)
        out["digest_html"] = dh
        return out

    return _call_with_retry(_call)



class PdfBillingExtract(BaseModel):
    amount_eur: float = 0.0
    next_renewal_date: str = ""
    billing_period: str = ""
    customer_code: str = ""
    notes: str = ""


def extract_billing_from_pdf(pdf_bytes, item):
    today_iso = datetime.date.today().isoformat()
    prompt = prompt_registry.render_user_prompt(
        "gmail_digest.pdf_billing",
        variables={"service": item.get("service", ""), "today_iso": today_iso},
    )
    def _call():
        cfg = ai_config.build_genai_config(
            system_instruction=prompt_registry.compose_system_prompt("gmail_digest.pdf_billing", model_id=ai_config.LITE_MODEL),
            response_schema=PdfBillingExtract,
            temperature=0.1,
            thinking_budget=0,
        )
        resp, used_m = ai_config.generate_with_fallback(
            client,
            ai_config.LITE_MODEL,
            [types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), prompt],
            config=cfg,
            fallback_model=MODEL,
        )
        _USAGE.record_response(used_m, resp, extra_kind="text")
        if resp.parsed is not None:
            return resp.parsed
        return PdfBillingExtract.model_validate(parse_json_text(resp.text, expect_array=False))

    return _call_with_retry(_call)


def enrich_billing_items_from_pdfs(billing_items, all_emails, max_pdfs=3, max_bytes=8_000_000):
    """Se una bolletta ha importo 0 o scadenza mancante e c'e un PDF allegato, estrae i dati dal PDF."""
    if not billing_items:
        return 0

    tokens_map = {acc.lower(): tok for acc, tok in ACCOUNTS if tok}
    services_cache = {}
    enriched = 0

    for item in billing_items:
        if enriched >= max_pdfs:
            break
        amt = float(item.get("amount_eur") or 0.0)
        due = str(item.get("next_renewal_date") or "").strip()
        if amt > 0.0 and due:
            continue

        found = _find_pdf_for_billing_item(item, all_emails)
        if not found:
            continue
        email_rec, pdf_att = found
        acc_key = email_rec["account"].lower()
        token = tokens_map.get(acc_key)
        if not token:
            continue

        try:
            if acc_key not in services_cache:
                services_cache[acc_key] = get_gmail_service(token)
            svc = services_cache[acc_key]
            att_resp = svc.users().messages().attachments().get(
                userId="me",
                messageId=email_rec["message_id"],
                id=pdf_att["attachment_id"],
            ).execute()
            pdf_bytes = base64.urlsafe_b64decode(att_resp["data"])
            if len(pdf_bytes) > max_bytes:
                print("[!] PDF allegato troppo grande, salto elaborazione.")
                continue

            extracted = extract_billing_from_pdf(pdf_bytes, item)
            updated_any = False
            if extracted.amount_eur > 0 and amt <= 0.0:
                item["amount_eur"] = round(float(extracted.amount_eur), 2)
                updated_any = True
            if extracted.next_renewal_date and not due:
                item["next_renewal_date"] = extracted.next_renewal_date.strip()
                updated_any = True

            extra_parts = [p for p in (extracted.billing_period, extracted.customer_code, extracted.notes) if p]
            if extra_parts:
                item["notes"] = f"[PDF] {' | '.join(extra_parts)}"[:200]
                updated_any = True

            if updated_any:
                enriched += 1
                print("[PDF] Arricchita una voce billing da allegato PDF.")
        except Exception as e:
            print(f"[!] Errore estrazione PDF: {e.__class__.__name__}")

    return enriched


# --- SOTTO-PROMPT 2: Confronto Prezzi Web ---
def run_subprompt_2_billing(billing_items):
    billing_rules = load_prompt_guidelines("billing_guidelines")
    prompt = f"""
Hai trovato questi abbonamenti, bollette, fatture o rinnovi nelle email dell'utente:
{json.dumps(billing_items, ensure_ascii=False, separators=(",", ":"))}
{billing_rules}
Usa Google Search per verificare i prezzi aggiornati sul mercato italiano/europeo di servizi alternativi equivalenti più economici (e controlla se esiste un piano ufficiale più conveniente, es. acquisto diretto sul sito web invece che tramite app store).

REGOLE DI FORMATTAZIONE:
- Scrivi in italiano usando SOLO tag HTML Telegram (<b>, <i>, <code>, <a href="URL">testo</a>).
- VIETATO usare Markdown (**, *, [testo](url)) o tag non supportati (<br>, <ul>, <li>, <p>).
- Per i link, usa SOLO URL reali restituiti dalla ricerca Google Search nel formato <a href="https://...">🔗 Vedi offerta</a>. Se per un servizio non hai un URL verificato, NON inventarlo e ometti il link.

Per ogni voce segui esattamente questo schema:
• <b>Nome servizio</b> — costo attuale e piano rilevato
• <b>Alternative (2-3):</b> nome, prezzo €/mese (o €/anno), risparmio stimato e link verificato
• <b>Consiglio pratico:</b> 1-2 righe azionabili
"""
    def _call():
        cfg = ai_config.build_genai_config(
            system_instruction=prompt_registry.compose_system_prompt("gmail_digest.billing_compare", model_id=MODEL, include_learned=False),
            temperature=0.2,
            tools=[{"google_search": {}}],
        )
        resp = ai_config.smart_generate_content(client, 
            model=MODEL,
            contents=prompt,
            config=cfg,
        )
        _USAGE.record_response(ai_config.resolve_used_model(resp, MODEL), resp, extra_kind="text", search_grounded=True)
        return resp.text.strip()

    return _call_with_retry(_call)


# --- SOTTO-PROMPT 3: Curatori Spotify + Email ---
def run_subprompt_3_curators(release, excluded_emails):
    promo_name = release["promo_card"]["filename"] if release["promo_card"] else "Nessuna Promo Card allegata"
    channel_key = "channel_b" if release["artist"] == channels.B() else "channel_a"
    curator_rule_items = _load_guideline_items("curator_guidelines", channel_key)
    sys_curators = prompt_registry.compose_system_prompt(
        "gmail_digest.curators",
        variables={"artist": release["artist"], "channel_key": channel_key},
        model_id=MODEL,
        include_learned=False,
        extra_rules=curator_rule_items,
    )

    format_label = (
        f"EP / Pack da {release.get('track_count', 1)} tracce"
        if int(release.get("track_count") or 1) > 1
        else "Singolo (1 traccia)"
    )
    # Metadati derivati da email DistroKid (non fidati).
    safe_release = {
        "artist": wrap_untrusted_text("distrokid_artist", str(release.get("artist", "")), max_chars=120),
        "title": wrap_untrusted_text("distrokid_title", str(release.get("title", "")), max_chars=200),
        "spotify_url": str(release.get("spotify_url", "")),
        "genre": wrap_untrusted_text("distrokid_genre", str(release.get("genre", "")), max_chars=120),
        "stores": wrap_untrusted_text("distrokid_stores", ", ".join(release.get("stores") or ["spotify"]), max_chars=200),
        "promo_name": wrap_untrusted_text("distrokid_promo", str(promo_name), max_chars=200),
    }
    prompt = prompt_registry.render_user_prompt(
        "gmail_digest.curators",
        variables={
            "artist": safe_release["artist"],
            "title": safe_release["title"],
            "spotify_url": safe_release["spotify_url"],
            "genre": safe_release["genre"],
            "format_label": format_label,
            "stores_label": safe_release["stores"],
            "promo_name": safe_release["promo_name"],
            "excluded_emails_json": json.dumps(excluded_emails, ensure_ascii=False, separators=(",", ":")),
        },
    )
    def _call():
        resp = ai_config.smart_generate_content(client, 
            model=MODEL,
            contents=prompt,
            config=ai_config.build_genai_config(system_instruction=sys_curators, tools=[{"google_search": {}}]),
        )
        _USAGE.record_response(ai_config.resolve_used_model(resp, MODEL), resp, extra_kind="text", search_grounded=True)
        return parse_json_text(resp.text, expect_array=True)

    return _call_with_retry(_call)

def _configure_runtime_io_and_timeout() -> float | None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    prev_timeout = socket.getdefaulttimeout()
    if os.environ.get("TESTING", "").strip() != "1":
        try:
            sec = max(5.0, float(os.environ.get("GMAIL_HTTP_TIMEOUT_SEC", "30")))
        except (TypeError, ValueError):
            sec = 30.0
        socket.setdefaulttimeout(sec)
    return prev_timeout


def main():
    mask_in_ci(*(acc.email for acc in gmail_accounts.get_accounts() if not acc.email.endswith("@example.com")))
    prev_timeout = _configure_runtime_io_and_timeout()
    try:
        return _run_main()
    finally:
        if os.environ.get("TESTING", "").strip() != "1":
            socket.setdefaulttimeout(prev_timeout)
        _USAGE.log_and_persist()


def _run_main():
    hop = workflow_handoff.get_continuation_hop()
    max_hops = workflow_handoff.get_max_continuation_hops(default=4)
    soft_budget_s, hard_budget_s = workflow_handoff.resolve_budget_seconds(
        "GMAIL_DIGEST_SOFT_BUDGET_S",
        "GMAIL_DIGEST_HARD_BUDGET_S",
        default_soft_s=420.0,
        default_hard_s=600.0,
    )
    checkpoint_active = (
        soft_budget_s > 0
        or hard_budget_s > 0
        or hop > 0
        or os.path.isfile(CHECKPOINT_FILE)
    )
    cp = workflow_handoff.load_checkpoint(CHECKPOINT_FILE) if checkpoint_active else {}
    if cp:
        print(f"♻️ [Digest] Riprendo dal checkpoint (hop={hop}/{max_hops}, fase precedente={cp.get('last_phase', 'n/d')}).", flush=True)

    all_emails = list(cp.get("all_emails") or [])
    fetch_status = [tuple(x) for x in (cp.get("fetch_status") or []) if isinstance(x, (list, tuple)) and len(x) == 3]
    fetched_accounts = set(cp.get("fetched_accounts") or [])
    auto_read_done_accounts = set(cp.get("auto_read_done_accounts") or [])
    auto_read_total = int(cp.get("auto_read_total") or 0)
    auto_read_perm_missing = bool(cp.get("auto_read_perm_missing") or False)
    digest_data = cp.get("digest_data") if isinstance(cp.get("digest_data"), dict) else None
    billing_items = list((digest_data or {}).get("billing_items") or [])
    curators_history = None
    pending_emails = None
    dk_state = None
    dk_state_changed = False

    def _sync_cp(phase_name: str) -> None:
        cp["last_phase"] = phase_name
        cp["hop"] = hop
        cp["all_emails"] = all_emails
        cp["fetch_status"] = [list(x) for x in fetch_status]
        cp["fetched_accounts"] = sorted(fetched_accounts)
        cp["auto_read_done_accounts"] = sorted(auto_read_done_accounts)
        cp["auto_read_total"] = auto_read_total
        cp["auto_read_perm_missing"] = auto_read_perm_missing
        if digest_data is not None:
            cp["digest_data"] = digest_data
        if checkpoint_active:
            workflow_handoff.save_checkpoint(CHECKPOINT_FILE, cp)

    with workflow_handoff.BudgetGuard(soft_budget_s=soft_budget_s, hard_budget_s=hard_budget_s) as budget:
        try:
            # 0. Leggi prima le email delle ultime 24h (con ripresa per casella)
            for acc, token in ACCOUNTS:
                if acc in fetched_accounts:
                    continue
                budget.check(f"fetch:{acc}")
                if not (token or "").strip():
                    print(f"[!] Token mancante per {account_label(acc)}: variabile refresh non impostata, casella non verificata.", flush=True)
                    fetch_status.append((acc, "missing_token", "token mancante/non impostato"))
                    fetched_accounts.add(acc)
                    continue
                try:
                    emails = fetch_unread_last_24h(acc, token)
                    all_emails.extend(emails)
                    print(f"[{account_label(acc)}] Trovate {len(emails)} email non lette (24h).", flush=True)
                    fetch_status.append((acc, "ok" if emails else "empty_ok", f"{len(emails)} non lette (24h)"))
                except Exception as e:
                    err_short = str(e).splitlines()[0][:120] if str(e) else type(e).__name__
                    print(f"[!] Errore lettura {account_label(acc)}: {redact(e)}", flush=True)
                    fetch_status.append((acc, "error", f"errore API/lettura: {err_short}"))
                fetched_accounts.add(acc)
                if checkpoint_active and len(fetched_accounts) < len(ACCOUNTS):
                    _sync_cp(f"fetch:{acc}")
                    budget.check(f"after_fetch:{acc}")

            verified = [a for a, st, _ in fetch_status if st in ("ok", "empty_ok")]
            unverified = [(a, st, d) for a, st, d in fetch_status if st not in ("ok", "empty_ok")]

            if not verified:
                if checkpoint_active:
                    workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
                workflow_handoff.write_github_handoff_outputs(needs_continue=False, next_hop=0)
                lines = ["📬 <b>Resoconto Gmail — impossibile verificare le caselle</b>", ""]
                lines.append("Nessuna casella Gmail è stata verificata correttamente (tutte in errore o token mancante).")
                lines.append("")
                for acc, st, d in fetch_status:
                    label = {"missing_token": "token mancante", "error": "errore lettura"}.get(st, st)
                    lines.append(f"• <code>{html.escape(acc)}</code>: {html.escape(label)} — {html.escape(d)}")
                lines.append("")
                lines.append("⚠️ Il digest non dichiara uno stato vuoto affidabile finché non si correggono token/accessi e si rilancia il job.")
                send_telegram_html("\n".join(lines))
                raise SystemExit(1)

            # 0b. Marca come lette le vecchie email non lette (>7gg), riprendibile per casella
            for acc, token in ACCOUNTS:
                if acc in auto_read_done_accounts:
                    continue
                if not (token or "").strip():
                    auto_read_done_accounts.add(acc)
                    continue
                budget.check(f"auto_read:{acc}")
                try:
                    marked_n, perm_err = auto_mark_old_unread_as_read(acc, token, days=AUTO_READ_OLDER_THAN_DAYS)
                except Exception as e:
                    print(f"[!] Errore auto-mark read {account_label(acc)}: {redact(e)}", flush=True)
                    marked_n, perm_err = 0, False
                auto_read_total += marked_n
                if perm_err:
                    auto_read_perm_missing = True
                if marked_n:
                    print(f"[{account_label(acc)}] Auto-segnate come lette {marked_n} email piu vecchie di {AUTO_READ_OLDER_THAN_DAYS} giorni.", flush=True)
                auto_read_done_accounts.add(acc)
                if checkpoint_active:
                    _sync_cp(f"auto_read:{acc}")
                    budget.check(f"after_auto_read:{acc}")

            pending_unsubs = load_json(PENDING_UNSUBS_FILE, [])
            unsub_candidates = collect_unsubscribe_candidates(all_emails, pending_unsubs)

            # 1. Resoconto principale + selezione disiscrizioni (eseguito una sola volta)
            if not cp.get("digest_sent"):
                budget.check("digest_triage")
                print(f"[Digest] Fase 1 — Triage AI su {len(all_emails)} email non lette...", flush=True)
                if all_emails:
                    digest_data = run_subprompt_1_digest(all_emails, unsub_candidates)
                else:
                    verified_labels = ", ".join(html.escape(a) for a, _st, _d in fetch_status if _st in ("ok", "empty_ok"))
                    unverified_parts = []
                    for a, st, d in fetch_status:
                        if st not in ("ok", "empty_ok"):
                            label = {"missing_token": "token mancante", "error": "errore lettura"}.get(st, st)
                            unverified_parts.append(f"{html.escape(a)} ({label}: {html.escape(d)})")
                    base_msg = (
                        f"Nessuna nuova email non letta nelle ultime 24 ore sulle caselle verificate "
                        f"({verified_labels})."
                    )
                    if unverified_parts:
                        base_msg += (
                            "\n\n⚠️ <b>Caselle NON verificate</b> (il conteggio non include questi account):\n• "
                            + "\n• ".join(unverified_parts)
                        )
                    digest_data = {
                        "digest_html": base_msg,
                        "billing_items": [],
                        "recommended_unsubscribes": [],
                    }
                today_str = datetime.datetime.now(ZoneInfo(os.environ.get("TIMEZONE") or "Europe/Rome")).strftime("%d/%m/%Y")
                auto_note = ""
                if auto_read_total > 0:
                    auto_note = f"\n\n🧹 <i>Auto-segnate come lette (&gt;{AUTO_READ_OLDER_THAN_DAYS}gg):</i> <b>{auto_read_total}</b> email"
                elif auto_read_perm_missing:
                    auto_note = "\n\n⚠️ <i>Auto-read &gt;7gg saltato: rigenera i token Gmail con scope <code>gmail.modify</code>.</i>"
                verify_note = ""
                if unverified:
                    verify_note = f"\n\n⚠️ <i>Non verificate ({len(unverified)}/{len(fetch_status)}):</i> " + ", ".join(
                        html.escape(a) for a, _st, _d in unverified
                    )
                send_telegram_html(
                    f"📬 <b>Resoconto Gmail — {today_str}</b>\n\n{digest_data.get('digest_html', 'Nessun dato.')}{auto_note}{verify_note}"
                )
                if all_emails:
                    send_mark_read_buttons(all_emails)
                cp["digest_sent"] = True
                billing_items = digest_data.get("billing_items", [])
                if checkpoint_active:
                    _sync_cp("digest_sent")
                    budget.check("after_digest_sent")
            else:
                digest_data = digest_data or {"digest_html": "", "billing_items": [], "recommended_unsubscribes": []}
                billing_items = digest_data.get("billing_items", [])

            # 2. Confronto prezzi + Scadenzario abbonamenti
            if not cp.get("billing_done"):
                budget.check("billing")
                print(f"[Digest] Fase 2 — Billing/PDF ({len(billing_items)} voci)...", flush=True)
                if billing_items:
                    try:
                        pdf_count = enrich_billing_items_from_pdfs(billing_items, all_emails)
                        if pdf_count:
                            print("[PDF] Arricchite voci billing da allegati PDF.", flush=True)
                    except Exception as e:
                        print(f"[!] Errore arricchimento PDF billing: {e.__class__.__name__}", flush=True)
                    billing_html = run_subprompt_2_billing(billing_items)
                    send_telegram_html(f"💶 <b>Confronto Prezzi &amp; Alternative</b>\n\n{billing_html}")

                # 2b. Scadenzario abbonamenti (pulizia spurie + upsert + alert anomalie prezzo + alert 5gg prima)
                subscriptions = load_json(SUBSCRIPTIONS_FILE, [])
                subs_changed = False
                price_anomalies = []
                if subscriptions_tracker.cleanup_non_subscriptions(subscriptions):
                    subs_changed = True
                if subscriptions_tracker.deduplicate_subscriptions(subscriptions):
                    subs_changed = True
                if subscriptions_tracker.advance_expired_renewals(subscriptions):
                    subs_changed = True
                if billing_items and subscriptions_tracker.upsert_subscriptions(subscriptions, billing_items, anomalies_out=price_anomalies):
                    subs_changed = True
                if price_anomalies:
                    subscriptions_tracker.notify_price_anomalies(price_anomalies, send_telegram_html)
                    print(f"Inviati {len(price_anomalies)} alert anomalie abbonamenti su Telegram.")
                if subscriptions_tracker.check_upcoming_renewals(subscriptions, send_telegram_html, days_ahead=5):
                    subs_changed = True
                if subs_changed:
                    save_json(SUBSCRIPTIONS_FILE, subscriptions)
                    print("Aggiornato subscriptions.json.")

                cp["billing_done"] = True
                if checkpoint_active:
                    _sync_cp("billing_done")
                    budget.check("after_billing")

            # 3. Proposte di disiscrizione
            if not cp.get("unsub_done"):
                budget.check("unsubscribes")
                # 3. Proposte di disiscrizione con consenso su Telegram
                cand_map = {(c["account"].lower(), c["sender_email"].lower()): c for c in unsub_candidates}
                rec_unsubs = digest_data.get("recommended_unsubscribes", []) or []
                ts_unsub = int(time.time())
                unsubs_added = 0
                for idx, rec in enumerate(rec_unsubs, start=1):
                    key = (str(rec.get("account", "")).lower(), str(rec.get("sender_email", "")).lower())
                    cand = cand_map.get(key)
                    if not cand:
                        continue
                    uid = f"u_{ts_unsub}_{idx}"
                    method_label = "Automatica (One-Click)" if cand["one_click"] else (
                        "Automatica (via email)" if cand["unsubscribe_mailto"] else "Link diretto"
                    )
                    record = {
                        "id": uid,
                        "status": "pending",
                        "timestamp": ts_unsub,
                        "account": cand["account"],
                        "sender_name": cand["sender_name"],
                        "sender_email": cand["sender_email"],
                        "sample_subject": cand["sample_subject"],
                        "reason": rec.get("reason", "Newsletter promozionale"),
                        "unsubscribe_url": cand["unsubscribe_url"],
                        "unsubscribe_mailto": cand["unsubscribe_mailto"],
                        "one_click": cand["one_click"],
                    }
                    pending_unsubs.append(record)
                    unsubs_added += 1

                    msg = (
                        f"🧹 <b>Vuoi disiscriverti da questo servizio?</b>\n"
                        f"📥 <b>Account:</b> <code>{html.escape(record['account'])}</code>\n"
                        f"🏷️ <b>Servizio:</b> {html.escape(record['sender_name'])} (<code>{html.escape(record['sender_email'])}</code>)\n"
                        f"✉️ <b>Esempio:</b> <i>{html.escape(record['sample_subject'])}</i>\n"
                        f"💡 <b>Motivo:</b> {html.escape(record['reason'])}\n"
                        f"⚙️ <b>Modalità:</b> {method_label}"
                    )
                    kb = {
                        "inline_keyboard": [[
                            {"text": "🚫 Disiscriviti", "callback_data": f"unsub_yes:{uid}"},
                            {"text": "✅ Mantieni", "callback_data": f"unsub_no:{uid}"},
                        ]]
                    }
                    send_telegram_html(msg, reply_markup=kb)

                if unsubs_added:
                    save_json(PENDING_UNSUBS_FILE, pending_unsubs)
                    print(f"Proposte {unsubs_added} disiscrizioni su Telegram.")

                cp["unsub_done"] = True
                if checkpoint_active:
                    _sync_cp("unsub_done")
                    budget.check("after_unsubscribes")

            # 3b. CRM Curatori
            curators_history = load_json(CURATORS_HISTORY_FILE, [])
            pending_emails = load_json(PENDING_EMAILS_FILE, [])
            if not cp.get("crm_done"):
                budget.check("curator_crm")
                # 3b. CRM Curatori: rileva risposte + follow-up a 7 giorni
                crm_changed = False
                try:
                    if curator_crm.process_curator_replies(
                        all_emails, curators_history, pending_emails, client, MODEL, send_telegram_html, usage_tracker=_USAGE
                    ):
                        crm_changed = True
                    if curator_crm.propose_7day_followups(
                        pending_emails, curators_history, client, MODEL, send_telegram_html, usage_tracker=_USAGE
                    ):
                        crm_changed = True
                except Exception as e:
                    print(f"[!] Errore CRM curatori: {redact(e)}")

                if crm_changed:
                    save_json(CURATORS_HISTORY_FILE, curators_history)
                    save_json(PENDING_EMAILS_FILE, pending_emails)

                cp["crm_done"] = True
                if checkpoint_active:
                    _sync_cp("crm_done")
                    budget.check("after_crm")

            # 4. DistroKid Multi-Store, YouTube sync, Buffer e Curatori
            budget.check("distrokid")
            print("[Digest] Fase 4 — Scansione DistroKid (7gg), YouTube sync, Buffer e Curatori...", flush=True)
            # 4. DistroKid Multi-Store & Multi-Traccia (finestra 7gg, stato granulare per step)
            distrokid_pool = list(all_emails)
            seen_msg_keys = {(e.get("account", "").lower(), e.get("message_id", "")) for e in distrokid_pool}
            for acc, token in ACCOUNTS:
                if not token:
                    continue
                try:
                    dk_emails = fetch_recent_distrokid_emails(acc, token, days=7)
                    for de in dk_emails:
                        mk = (de.get("account", "").lower(), de.get("message_id", ""))
                        if mk not in seen_msg_keys:
                            distrokid_pool.append(de)
                            seen_msg_keys.add(mk)
                except Exception as e:
                    print(f"[!] Errore ricerca DistroKid su {account_label(acc)}: {redact(e)}")

            dk_state = load_json(DISTROKID_PROCESSED_FILE, {})
            if not isinstance(dk_state, dict):
                dk_state = {}
            dk_state = distrokid_releases.ensure_state_shape(dk_state)
            used_promo_ids = set()
            for _rec in (dk_state.get("releases") or {}).values():
                if isinstance(_rec, dict):
                    pid = str(_rec.get("promo_card_id") or "")
                    if not pid and isinstance(_rec.get("promo_card"), dict):
                        pid = distrokid_releases.promo_card_id(_rec.get("promo_card"))
                    if pid:
                        used_promo_ids.add(pid)

            all_dk_releases = distrokid_releases.aggregate_distrokid_releases(distrokid_pool, used_promo_card_ids=used_promo_ids)
            if not all_dk_releases:
                print("Nessuna uscita DistroKid rilevata negli ultimi 7 giorni.")
                if checkpoint_active:
                    workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
                workflow_handoff.write_github_handoff_outputs(needs_continue=False, next_hop=0)
                if hop > 0:
                    send_telegram_html(f"✅ <b>Digest Gmail completato</b> (continuazione hop {hop}/{max_hops}).")
                return
            dk_state_changed = False

            legacy_processed_urls = {
                item.get("spotify_url") for item in pending_emails if item.get("spotify_url")
            }

            spotify_releases = []
            budget.check("distrokid_loop")
            for rel in all_dk_releases:
                entry, chg = distrokid_releases.merge_release_into_state(dk_state, rel, legacy_processed_urls)
                if chg:
                    dk_state_changed = True
                if rel.get("spotify_url"):
                    spotify_releases.append((rel, entry))
                else:
                    print(f"[DistroKid] Rilascio '{rel['title']}' ({rel['artist']}) rilevato su {rel.get('stores')} — in attesa di Spotify.")

            if not spotify_releases:
                if dk_state_changed:
                    save_json(DISTROKID_PROCESSED_FILE, dk_state)
                print("Nessuna uscita DistroKid attiva su Spotify negli ultimi 7 giorni.")
                if checkpoint_active:
                    workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
                workflow_handoff.write_github_handoff_outputs(needs_continue=False, next_hop=0)
                if hop > 0:
                    send_telegram_html(f"✅ <b>Digest Gmail completato</b> (continuazione hop {hop}/{max_hops}).")
                return

            # 4a. Step 1: Sync automatico link Spotify su YouTube
            yt_targets = [rel for rel, entry in spotify_releases if not entry["steps"].get("youtube_synced")]
            if yt_targets:
                try:
                    music_history = load_json(HISTORY_FILE, [])
                    if youtube_spotify_sync.sync_releases_to_youtube(yt_targets, music_history, send_telegram_html):
                        save_json(HISTORY_FILE, music_history)
                        print("Aggiornato history.json con i link Spotify sincronizzati su YouTube.")
                    synced_urls = {h.get("spotify_url") for h in music_history if h.get("yt_spotify_synced") and h.get("spotify_url")}
                    for rel, entry in spotify_releases:
                        if rel["spotify_url"] in synced_urls and not entry["steps"].get("youtube_synced"):
                            entry["steps"]["youtube_synced"] = True
                            dk_state_changed = True
                except Exception as e:
                    print(f"[!] Errore sync YouTube-Spotify: {redact(e)}")

            # 4b. Step 2: Rilancio su Buffer granulare (recupera Instagram se la Promo Card arriva dopo!)
            tokens_map = {acc.lower(): tok for acc, tok in ACCOUNTS if tok}
            for rel, entry in spotify_releases:
                steps = entry["steps"]
                needed_svcs = {svc for svc in ("instagram", "threads") if not steps.get(f"buffer_{svc}")}
                if not needed_svcs:
                    continue
                if needed_svcs == {"instagram"} and not rel.get("promo_card"):
                    continue
                try:
                    svc_res = {}
                    buffer_spotify_relaunch.relaunch_releases_on_buffer(
                        [rel],
                        set(),
                        get_gmail_service,
                        tokens_map,
                        send_telegram_fn=send_telegram_html,
                        allowed_services=needed_svcs,
                        service_results=svc_res,
                    )
                    posted_map = svc_res.get(rel["spotify_url"], {})
                    for svc, ok_flag in posted_map.items():
                        if ok_flag and not steps.get(f"buffer_{svc}"):
                            steps[f"buffer_{svc}"] = True
                            dk_state_changed = True
                except Exception as e:
                    entry["last_error"] = f"buffer: {str(e)[:300]}"
                    dk_state_changed = True
                    print(f"[!] Errore rilancio Spotify su Buffer per {rel['title']}: {redact(e)}")
                    send_telegram_html(
                        f"⚠️ <b>Rilancio Buffer fallito per {html.escape(rel['title'])}</b>: <code>{html.escape(str(e)[:180])}</code>"
                    )

            # 4c. Step 3: Ricerca Curatori Spotify + Bozza Email su Telegram
            cutoff = time.time() - (30 * 86400)
            permanent_blacklist = curator_crm.get_blacklisted_curator_emails()
            excluded = sorted({
                str(item.get("to_email") or "").strip().lower()
                for item in curators_history
                if isinstance(item, dict) and str(item.get("to_email") or "").strip()
                and (float(item.get("timestamp") or 0) >= cutoff or item.get("reply_outcome") == "paid_pitch_scam")
            } | permanent_blacklist)

            for rel, entry in spotify_releases:
                surl = rel["spotify_url"]
                if entry["steps"].get("curators_proposed"):
                    print(f"Curatori già proposti in precedenza: {rel['title']} ({surl})")
                    continue

                try:
                    proposals = run_subprompt_3_curators(rel, excluded) or []
                except Exception as e:
                    entry["last_error"] = f"curators: {str(e)[:120]}"
                    dk_state_changed = True
                    print(f"[!] Errore ricerca curatori per {rel['title']}: {redact(e)}")
                    send_telegram_html(
                        f"⚠️ <b>Nuova uscita Spotify rilevata</b> (<b>{html.escape(rel['title'])}</b> — {html.escape(rel['artist'])}), "
                        f"ma la ricerca curatori è fallita: <code>{html.escape(str(e)[:180])}</code>"
                    )
                    continue

                ts = int(time.time())
                sent_for_rel = 0
                for idx, p in enumerate(proposals, start=1):
                    to_email = str(p.get("to_email", "")).strip().lower()
                    if not to_email or to_email in excluded or to_email in permanent_blacklist:
                        continue

                    mail_id = f"m_{ts}_{idx}"
                    excluded.append(to_email)

                    curators_history.append({
                        "to_email": to_email,
                        "curator_name": p.get("curator_name", ""),
                        "playlist_name": p.get("playlist_name", ""),
                        "artist": rel["artist"],
                        "title": rel["title"],
                        "timestamp": ts,
                    })

                    record = {
                        "id": mail_id,
                        "status": "pending",
                        "timestamp": ts,
                        "spotify_url": surl,
                        "sender_account": rel["sender_account"],
                        "source_account": rel["source_account"],
                        "artist": rel["artist"],
                        "title": rel["title"],
                        "curator_name": p.get("curator_name", ""),
                        "playlist_name": p.get("playlist_name", ""),
                        "to_email": to_email,
                        "subject": p.get("subject", ""),
                        "body": p.get("body", ""),
                        "promo_card": rel["promo_card"],
                    }
                    pending_emails.append(record)
                    sent_for_rel += 1

                    card_label = rel["promo_card"]["filename"] if rel["promo_card"] else "Nessuno"
                    stores_lbl = ", ".join(rel.get("stores") or ["spotify"])
                    tracks_lbl = f" • {rel.get('track_count', 1)} tracce" if int(rel.get("track_count") or 1) > 1 else ""
                    msg = (
                        f"🎧 <b>Proposta Email Curatore ({html.escape(rel['artist'])}{tracks_lbl})</b>\n"
                        f"📤 <b>Da:</b> <code>{html.escape(rel['sender_account'])}</code>\n"
                        f"👤 <b>A:</b> {html.escape(record['curator_name'])} (<code>{html.escape(to_email)}</code>)\n"
                        f"🎵 <b>Playlist:</b> {html.escape(record['playlist_name'])}\n"
                        f"🌍 <b>Store:</b> <code>{html.escape(stores_lbl)}</code>\n"
                        f"📎 <b>Allegato:</b> <code>{html.escape(card_label)}</code>\n\n"
                        f"<b>Oggetto:</b> {html.escape(record['subject'])}\n\n"
                        f"{html.escape(record['body'])}"
                    )
                    kb = {
                        "inline_keyboard": [[
                            {"text": "📤 Invia Email", "callback_data": f"mail_send:{mail_id}"},
                            {"text": "🗑️ Cestina", "callback_data": f"mail_trash:{mail_id}"},
                        ]]
                    }
                    send_telegram_html(msg, reply_markup=kb)

                if sent_for_rel > 0:
                    entry["steps"]["curators_proposed"] = True
                    entry.pop("last_error", None)
                    dk_state_changed = True
                else:
                    send_telegram_html(
                        f"ℹ️ <b>Uscita Spotify rilevata</b> (<b>{html.escape(rel['title'])}</b> — {html.escape(rel['artist'])}), "
                        f"ma nessun nuovo curatore fuori blacklist è stato trovato in questo run."
                    )

            save_json(CURATORS_HISTORY_FILE, curators_history)
            save_json(PENDING_EMAILS_FILE, pending_emails)
            if dk_state_changed:
                save_json(DISTROKID_PROCESSED_FILE, dk_state)
            print("Aggiornati curators_history.json, pending_emails.json e distrokid_processed.json.", flush=True)

            if checkpoint_active:
                workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
            workflow_handoff.write_github_handoff_outputs(needs_continue=False, next_hop=0)
            if hop > 0:
                send_telegram_html(f"✅ <b>Digest Gmail completato</b> (continuazione hop {hop}/{max_hops}).")

        except workflow_handoff.TimeBudgetExceeded as exc:
            print(f"⏳ [Digest] {exc} — salvo checkpoint per continuazione automatica.", flush=True)
            if isinstance(curators_history, list):
                save_json(CURATORS_HISTORY_FILE, curators_history)
            if isinstance(pending_emails, list):
                save_json(PENDING_EMAILS_FILE, pending_emails)
            if dk_state_changed and isinstance(dk_state, dict):
                save_json(DISTROKID_PROCESSED_FILE, dk_state)

            next_hop = hop + 1
            if next_hop <= max_hops:
                checkpoint_active = True
                _sync_cp(f"paused:{exc.phase}")
                workflow_handoff.write_github_handoff_outputs(
                    needs_continue=True,
                    next_hop=next_hop,
                    phase=exc.phase,
                )
                send_telegram_html(
                    f"⏳ <b>Digest Gmail in pausa al limite tempo</b> (fase <code>{html.escape(exc.phase)}</code>, "
                    f"hop {hop}/{max_hops}).\n"
                    f"Checkpoint salvato: avvio automaticamente il flusso di continuazione (hop {next_hop}/{max_hops})..."
                )
            else:
                workflow_handoff.clear_checkpoint(CHECKPOINT_FILE)
                workflow_handoff.write_github_handoff_outputs(
                    needs_continue=False,
                    next_hop=0,
                    phase=exc.phase,
                )
                send_telegram_html(
                    f"⚠️ <b>Digest Gmail fermato al limite massimo continuazioni</b> ({max_hops} hop, "
                    f"fase <code>{html.escape(exc.phase)}</code>). Rilancia <code>/digest</code> per completare."
                )
            return

def _post_telegram_resilient(method: str, payload: dict, retries: int = 4) -> dict:
    """Invia messaggi/notifiche Telegram con retry su ConnectionResetError / SSL / timeout transitori."""
    tg_tok = os.environ.get("TELEGRAM_TOKEN", "").strip() or globals().get("TELEGRAM_TOKEN", "")
    url = f"https://api.telegram.org/bot{tg_tok}/{method}"
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(min(12, 2 ** attempt))
                continue
            resp.raise_for_status()
            try:
                data = resp.json()
                return data if isinstance(data, dict) else {"ok": True}
            except Exception:
                return {"ok": True}
        except (requests.exceptions.RequestException, ConnectionResetError, OSError) as exc:
            last_exc = exc
            resp = getattr(exc, "response", None)
            status = getattr(resp, "status_code", None)
            # Non ritentare su errori HTTP non transitori (4xx diversi da 429).
            if status is not None and status not in (429, 500, 502, 503, 504):
                raise
            if attempt < retries:
                delay = min(12, 2 * attempt)
                print(f"[Telegram Digest] Reset/errore rete ({exc.__class__.__name__}), retry {attempt}/{retries} tra {delay}s...")
                time.sleep(delay)
            else:
                raise
    raise RuntimeError(f"Telegram {method} fallito dopo {retries} tentativi: {last_exc}")


if __name__ == "__main__":
    main()
