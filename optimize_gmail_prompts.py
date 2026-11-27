import html
import json
import os
import time
from datetime import datetime, timezone
import requests
from usage_tracker import RunUsageTracker
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import ai_config

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
FORCE_OPTIMIZE = os.environ.get("FORCE_OPTIMIZE", "0").strip() == "1"

PROMPTS_FILE = "gmail_prompts.json"
PENDING_EMAILS_FILE = "pending_emails.json"
PENDING_UNSUBS_FILE = "pending_unsubscribes.json"
CURATORS_HISTORY_FILE = "curators_history.json"
MODEL = "gemini-3.8-flash"

client = genai.Client(api_key=GOOGLE_API_KEY)


class OptimizedGmailPrompts(BaseModel):
    digest_guidelines: list[str] = Field(min_length=2, max_length=6)
    billing_guidelines: list[str] = Field(min_length=1, max_length=5)
    itphonk_curators: list[str] = Field(min_length=2, max_length=7)
    spim_curators: list[str] = Field(min_length=2, max_length=7)
    unsubscribe_guidelines: list[str] = Field(min_length=2, max_length=7)
    changelog_summary: str



def _call_with_retry(fn, retries=3, delays=(5, 15, 30)):
    last_err = None
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(delays[min(attempt, len(delays) - 1)])
    raise RuntimeError(f"Chiamata Gemini fallita dopo {retries} tentativi: {last_err}") from last_err


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def sanitize_rules(rules, max_items, max_len=160):
    cleaned = []
    for r in rules:
        s = " ".join(str(r).strip().split())
        if s:
            cleaned.append(s[:max_len])
        if len(cleaned) >= max_items:
            break
    return cleaned


def compact_old_records(pending_emails, max_age_days=45):
    """Rimuove il body pesante dai record email già chiusi più vecchi di 45 giorni."""
    cutoff = time.time() - (max_age_days * 86400)
    compacted = 0
    for item in pending_emails:
        if item.get("status") not in ("sent", "discarded"):
            continue
        if item.get("timestamp", 0) and item["timestamp"] < cutoff:
            if "body" in item:
                item.pop("body", None)
                item.pop("promo_card", None)
                compacted += 1
    return compacted



def compact_closed_unsubscribes(pending_unsubs):
    """Rimuove URL JWT e mailto pesanti dai record gia chiusi per evitare il limite 1MB di GitHub."""
    compacted = 0
    for u in pending_unsubs:
        if u.get("status") in ("unsubscribed", "kept", "manual_link_sent"):
            if u.get("unsubscribe_url") or u.get("unsubscribe_mailto"):
                u["unsubscribe_url"] = ""
                u["unsubscribe_mailto"] = ""
                compacted += 1
    return compacted


def optimize_gmail_prompts(current_prompts, pending_emails, pending_unsubs, curators_history=None):
    curators_history = curators_history or []
    crm_wins = [c for c in curators_history if c.get('reply_outcome') in ('positive_added', 'needs_assets')][-15:]
    crm_losses = [c for c in curators_history if c.get('reply_outcome') in ('rejected', 'paid_pitch_scam')][-15:]
    sent_mails = [m for m in pending_emails if m.get("status") == "sent"][-20:]
    trashed_mails = [m for m in pending_emails if m.get("status") == "discarded"][-20:]
    unsubscribed = [u for u in pending_unsubs if u.get("status") in ("unsubscribed", "manual_link_sent")][-25:]
    kept = [u for u in pending_unsubs if u.get("status") == "kept"][-25:]

    total_signals = len(sent_mails) + len(trashed_mails) + len(unsubscribed) + len(kept) + len(crm_wins) + len(crm_losses)
    if not FORCE_OPTIMIZE and total_signals < 4:
        return current_prompts, "Soglia minima non raggiunta (servono almeno 4 decisioni su Telegram)."

    def _c_mail(lst):
        return [
            {"artist": m.get("artist"), "curator": m.get("curator_name"), "playlist": m.get("playlist_name"), "to": m.get("to_email")}
            for m in lst
        ]

    def _c_unsub(lst):
        return [
            {"service": u.get("sender_name"), "email": u.get("sender_email"), "reason": u.get("reason")}
            for u in lst
        ]

    prompt = f"""
Sei un Meta-Prompt Engineer. Analizza le decisioni reali prese dall'utente su Telegram (quali email ai curatori ha inviato vs cestinato, e da quali servizi si è disiscritto vs quali ha mantenuto) per migliorare progressivamente le linee guida di gmail_prompts.json.

REGOLE RIGIDE:
- Ogni linea guida deve essere breve, concreta e azionabile (max 150 caratteri).
- Mantieni sempre il divieto di disiscrivere servizi transazionali/essenziali.
- Non rimuovere MAI le direttive sui link diretti (<a href> per Gmail e per le pagine prezzi/alternative).
- Scrivi in italiano chiaro e sintetico.

PROMPTS ATTUALI:
{json.dumps({k: v for k, v in current_prompts.items() if k != "previous_snapshot"}, ensure_ascii=False, separators=(",", ":"))}

EMAIL CURATORI APPROVATE E INVIATE (piacciono all'utente):
{json.dumps(_c_mail(sent_mails), ensure_ascii=False, separators=(",", ":"))}

EMAIL CURATORI CESTINATE (non piacciono all'utente):
{json.dumps(_c_mail(trashed_mails), ensure_ascii=False, separators=(",", ":"))}

SERVIZI DA CUI L'UTENTE SI È DISISCRITTO:
{json.dumps(_c_unsub(unsubscribed), ensure_ascii=False, separators=(",", ":"))}

ESITI CRM REALI POSITIVI (curatori che hanno risposto bene o aggiunto il brano — replica questo stile):
{json.dumps(crm_wins, ensure_ascii=False, separators=(",", ":"))}

ESITI CRM REALI NEGATIVI / PAY-TO-PLAY (evita curatori/stili simili):
{json.dumps(crm_losses, ensure_ascii=False, separators=(",", ":"))}

SERVIZI CHE L'UTENTE HA SCELTO DI MANTENERE (non proporre categorie simili):
{json.dumps(_c_unsub(kept), ensure_ascii=False, separators=(",", ":"))}
"""
    _ut = RunUsageTracker("optimize_gmail_prompts.py")
    resp = _call_with_retry(lambda: ai_config.smart_generate_content(client, 
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=OptimizedGmailPrompts,
        ),
    ))
    _ut.record_response(MODEL, resp, extra_kind="text")
    _ut.log_and_persist()
    if resp.parsed is None:
        raise ValueError("Risposta Gemini vuota (parsed=None).")
    res: OptimizedGmailPrompts = resp.parsed

    snapshot = {k: v for k, v in current_prompts.items() if k != "previous_snapshot"}
    new_prompts = json.loads(json.dumps(snapshot))
    new_prompts["version"] = int(current_prompts.get("version", 1)) + 1
    new_prompts["last_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    new_prompts["previous_snapshot"] = snapshot
    new_prompts["digest_guidelines"] = sanitize_rules(res.digest_guidelines, 6)
    new_prompts["billing_guidelines"] = sanitize_rules(res.billing_guidelines, 5)
    new_prompts.setdefault("curator_guidelines", {})
    new_prompts["curator_guidelines"]["itphonk"] = sanitize_rules(res.itphonk_curators, 7)
    new_prompts["curator_guidelines"]["spim"] = sanitize_rules(res.spim_curators, 7)
    new_prompts["unsubscribe_guidelines"] = sanitize_rules(res.unsubscribe_guidelines, 7)
    return new_prompts, res.changelog_summary.strip()


def notify_telegram(version, summary):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": f"🧠 <b>Gmail Prompt Auto-Optimizer v{version}</b>\n\n{html.escape(summary)}",
            "parse_mode": "HTML",
        },
        timeout=15,
    )


def main():
    current_prompts = load_json(PROMPTS_FILE, {})
    pending_emails = load_json(PENDING_EMAILS_FILE, [])
    pending_unsubs = load_json(PENDING_UNSUBS_FILE, [])

    compacted = compact_old_records(pending_emails)
    if compacted:
        save_json(PENDING_EMAILS_FILE, pending_emails)
        print(f"🧹 Compattati {compacted} record email obsoleti.")

    compacted_u = compact_closed_unsubscribes(pending_unsubs)
    if compacted_u:
        save_json(PENDING_UNSUBS_FILE, pending_unsubs)
        print(f"🧹 Compattati {compacted_u} record disiscrizione (rimossi URL JWT).")

    curators_history = load_json(CURATORS_HISTORY_FILE, [])
    new_prompts, summary = optimize_gmail_prompts(current_prompts, pending_emails, pending_unsubs, curators_history)
    if new_prompts.get("version") != current_prompts.get("version"):
        save_json(PROMPTS_FILE, new_prompts)
        notify_telegram(new_prompts["version"], summary)
        print(f"✅ gmail_prompts.json aggiornato alla v{new_prompts['version']}: {summary}")
    else:
        print(f"ℹ️ Nessun aggiornamento: {summary}")


if __name__ == "__main__":
    main()
