import base64
import datetime
import email.utils
import html
import json
import os
import re
import time
import urllib.parse
import requests
import curator_crm
import subscriptions_tracker
import youtube_spotify_sync
import buffer_spotify_relaunch
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from typing import Literal
from pydantic import BaseModel, Field

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
CLIENT_ID = os.environ["GMAIL_CLIENT_ID"]
CLIENT_SECRET = os.environ["GMAIL_CLIENT_SECRET"]

ACCOUNTS = [
    ("imerio91@gmail.com", os.environ.get("GMAIL_REFRESH_IMERIO91", "")),
    ("imerio.spagnuolo@gmail.com", os.environ.get("GMAIL_REFRESH_SPAGNUOLO", "")),
    ("spimaiproject@gmail.com", os.environ.get("GMAIL_REFRESH_SPIM", "")),
    ("itphonk0@gmail.com", os.environ.get("GMAIL_REFRESH_ITPHONK", "")),
]

CURATORS_HISTORY_FILE = "curators_history.json"
PENDING_EMAILS_FILE = "pending_emails.json"
PENDING_UNSUBS_FILE = "pending_unsubscribes.json"
GMAIL_PROMPTS_FILE = "gmail_prompts.json"
SUBSCRIPTIONS_FILE = "subscriptions.json"
HISTORY_FILE = "history.json"
DISTROKID_PROCESSED_FILE = "distrokid_processed.json"
MODEL = "gemini-3.8-flash"

client = genai.Client(api_key=GOOGLE_API_KEY)


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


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


def parse_json_text(text, expect_array=False):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pattern = r"\[.*\]" if expect_array else r"\{.*\}"
        match = re.search(pattern, cleaned, re.S)
        if not match:
            raise
        return json.loads(match.group(0))


def load_prompt_guidelines(section, subkey=None):
    data = load_json(GMAIL_PROMPTS_FILE, {})
    node = data.get(section, [])
    if subkey and isinstance(node, dict):
        node = node.get(subkey, [])
    if not node:
        return ""
    return "\nLINEE GUIDA APPRESE (applica rigorosamente):\n" + "\n".join(f"- {r}" for r in node) + "\n"


def build_gmail_url(account_email, message_id):
    return f"https://mail.google.com/mail/?authuser={urllib.parse.quote(account_email)}#all/{message_id}"


def sanitize_telegram_html(text):
    """Pulisce eventuali tag HTML non supportati da Telegram preservando <b>, <i>, <code> e <a href>."""
    s = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.IGNORECASE)
    s = re.sub(r"</?(?:p|div|ul|ol|li|h[1-6])[^>]*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def get_gmail_service(refresh_token):
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=[
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        ],
    )
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def parse_unsubscribe_headers(headers):
    raw_unsub = headers.get("list-unsubscribe", "")
    raw_post = headers.get("list-unsubscribe-post", "")
    if not raw_unsub:
        return None
    urls = re.findall(r"<(https?://[^>]+)>", raw_unsub, re.IGNORECASE)
    mailtos = re.findall(r"<(mailto:[^>]+)>", raw_unsub, re.IGNORECASE)
    if not urls and not mailtos:
        return None
    return {
        "unsubscribe_url": urls[0] if urls else "",
        "unsubscribe_mailto": mailtos[0] if mailtos else "",
        "one_click": "one-click" in raw_post.lower() and bool(urls),
    }


def extract_body_and_attachments(payload):
    plain_text = ""
    html_text = ""
    html_spotify_links = []
    attachments = []

    def walk(part):
        nonlocal plain_text, html_text
        mime = part.get("mimeType", "")
        filename = part.get("filename", "")
        body = part.get("body", {})
        if filename and body.get("attachmentId"):
            attachments.append({
                "filename": filename,
                "attachment_id": body["attachmentId"],
                "mime_type": mime,
            })
        elif mime == "text/plain" and body.get("data") and not plain_text:
            plain_text = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
        elif mime == "text/html" and body.get("data"):
            raw_html = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
            for href in re.findall(r'href=["\'](https?://[^"\']+)["\']', raw_html, flags=re.IGNORECASE):
                u = html.unescape(href).strip()
                if "open.spotify.com/" in u.lower() and u not in html_spotify_links:
                    html_spotify_links.append(u)
            if not html_text:
                cleaned_h = re.sub(r"</?(?:br|p|div|li|tr|h[1-6])[^>]*>", "\n", raw_html, flags=re.IGNORECASE)
                html_text = re.sub(r"<[^>]+>", " ", cleaned_h)
        for sub in part.get("parts", []):
            walk(sub)

    walk(payload)
    body_text = plain_text or html_text
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in body_text.splitlines()]
    clean_body = "\n".join(ln for ln in lines if ln)
    missing_links = [u for u in html_spotify_links if u not in clean_body]
    if missing_links:
        clean_body = f"{clean_body}\n" + "\n".join(missing_links)
    return clean_body.strip(), attachments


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


def fetch_unread_last_24h(account_email, refresh_token):
    return _fetch_gmail_by_query(account_email, refresh_token, "is:unread newer_than:1d", max_results=40)


def fetch_recent_distrokid_emails(account_email, refresh_token, days=7):
    """Cerca email DistroKid degli ultimi N giorni (anche gia lette) per non perdere uscite Spotify o Promo Card."""
    return _fetch_gmail_by_query(account_email, refresh_token, f"from:distrokid.com newer_than:{int(days)}d", max_results=25)


def detect_distrokid_spotify(all_emails):
    releases = []
    promo_cards = []
    seen_urls = set()

    for e in all_emails:
        if "distrokid.com" not in str(e.get("from", "")).lower():
            continue
        for att in (e.get("attachments") or []):
            if str(att.get("filename", "")).lower().endswith((".jpg", ".jpeg", ".png")):
                promo_cards.append({
                    "account": e["account"],
                    "message_id": e["message_id"],
                    "subject": e.get("subject", ""),
                    "filename": att["filename"],
                    "decoded_filename": urllib.parse.unquote(att["filename"]),
                    "attachment_id": att["attachment_id"],
                })

    for e in all_emails:
        if "distrokid.com" not in str(e.get("from", "")).lower():
            continue
        subj = str(e.get("subject", ""))
        body = str(e.get("full_text") or e.get("body") or "")
        url_match = re.search(
            r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:album|track)/[A-Za-z0-9]+",
            body,
            re.IGNORECASE,
        )
        if not url_match:
            continue
        spotify_url = re.sub(
            r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?",
            "https://open.spotify.com/",
            url_match.group(0),
            flags=re.IGNORECASE,
        )
        if spotify_url in seen_urls:
            continue
        seen_urls.add(spotify_url)

        artist_m = re.search(
            r"(?:Artista|Artist)\s*:\s*([^\n\*]+?)(?:\s+(?:Titolo|Album|Title|Numero)|$)",
            body,
            re.IGNORECASE | re.MULTILINE,
        )
        title_m = re.search(
            r"(?:Titolo dell'album|Titolo|Album title|Title)\s*:\s*([^\n\*]+?)(?:\s+(?:Numero|Tracks|Questo)|$)",
            body,
            re.IGNORECASE | re.MULTILINE,
        )
        subj_quote = re.search(r'[«"]([^«"]{2,100})[»"]', subj)
        if artist_m:
            artist = artist_m.group(1).strip()
        elif "itphonk" in f"{e.get('account', '')} {subj} {body[:400]}".lower():
            artist = "ItPhonk"
        else:
            artist = "spim ai project"
        title = title_m.group(1).strip() if title_m else (subj_quote.group(1).strip() if subj_quote else subj)
        is_itphonk = "itphonk" in artist.lower()

        matched_card = None
        norm_title = re.sub(r"[^a-z0-9]+", "", title.lower())
        needle = norm_title[:12] if len(norm_title) >= 4 else norm_title
        for pc in promo_cards:
            norm_subj = re.sub(r"[^a-z0-9]+", "", pc["subject"].lower())
            norm_fn = re.sub(r"[^a-z0-9]+", "", pc["decoded_filename"].lower())
            if needle and (needle in norm_subj or needle in norm_fn):
                matched_card = {
                    "account": pc["account"],
                    "message_id": pc["message_id"],
                    "filename": pc["filename"],
                    "attachment_id": pc["attachment_id"],
                }
                break

        releases.append({
            "source_account": e["account"],
            "sender_account": "itphonk0@gmail.com" if is_itphonk else "spimaiproject@gmail.com",
            "artist": "ItPhonk" if is_itphonk else "spim ai project",
            "genre": "Phonk / Brazilian Funk / Drift Phonk" if is_itphonk else "Dance / EDM / Eurodance / Hard Techno / Glitchcore",
            "title": title,
            "spotify_url": spotify_url,
            "promo_card": matched_card,
        })
    return releases


def collect_unsubscribe_candidates(all_emails, pending_unsubs):
    """Raccoglie mittenti con header List-Unsubscribe non ancora gestiti (né kept né unsubscribed né pending)."""
    decided = {
        (u.get("account", "").lower(), u.get("sender_email", "").lower())
        for u in pending_unsubs
        if u.get("status") in ("pending", "approved", "unsubscribed", "manual_link_sent", "kept")
    }
    candidates = {}
    for e in all_emails:
        uinfo = e.get("unsubscribe_info")
        sender_email = e.get("sender_email", "")
        if not uinfo or not sender_email:
            continue
        key = (e["account"].lower(), sender_email)
        if key in decided:
            continue
        if key not in candidates:
            candidates[key] = {
                "account": e["account"],
                "sender_email": sender_email,
                "sender_name": e.get("sender_name") or sender_email,
                "sample_subject": e.get("subject", "")[:120],
                "count_24h": 1,
                **uinfo,
            }
        else:
            candidates[key]["count_24h"] += 1
    return list(candidates.values())


def split_telegram_chunks(text, max_len=3900):
    """Divide il testo rispettando i ritorni a capo per non spezzare tag HTML."""
    if len(text) <= max_len:
        return [text]
    chunks, current = [], []
    cur_len = 0
    for line in text.splitlines(keepends=True):
        if cur_len + len(line) > max_len and current:
            chunks.append("".join(current))
            current, cur_len = [], 0
        if len(line) > max_len:
            for i in range(0, len(line), max_len):
                chunks.append(line[i:i + max_len])
        else:
            current.append(line)
            cur_len += len(line)
    if current:
        chunks.append("".join(current))
    return chunks


def send_telegram_html(text, reply_markup=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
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
        r = requests.post(url, json=payload, timeout=15)
        if not r.ok:
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=15)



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
    compact = [
        {
            "account": e["account"],
            "from": e["from"],
            "subject": e["subject"],
            "gmail_url": e.get("gmail_url", ""),
            "body_preview": (e.get("body") or e.get("snippet") or "")[
                :(
                    1200 if any(k in (e.get("subject", "") + " " + e.get("snippet", "")).lower() for k in billing_kw)
                    else (180 if any(pk in (e.get("subject", "") + " " + e.get("snippet", "")).lower() for pk in ("black friday", "cyber monday", "% off", "sconto", "promo", "newsletter")) else 500)
                )
            ],
        }
        for e in all_emails[:80]
    ]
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
    digest_rules = load_prompt_guidelines("digest_guidelines")
    unsub_rules = load_prompt_guidelines("unsubscribe_guidelines")
    today_iso = datetime.date.today().isoformat()

    prompt = f"""
Sei un assistente esecutivo. Data odierna: {today_iso}.
Analizza le email non lette delle ultime 24 ore provenienti dalle 4 caselle Gmail dell'utente:
{json.dumps(compact, ensure_ascii=False, separators=(",", ":"))}

Candidati con header List-Unsubscribe rilevati oggi:
{json.dumps(compact_unsub, ensure_ascii=False, separators=(",", ":"))}
{digest_rules}{unsub_rules}
REGOLE DI OUTPUT:
1. "digest_html": resoconto DETTAGLIATO, ordinato e operativo in italiano.
   - Formattazione: usa SOLO tag HTML supportati da Telegram (<b>, <i>, <code>, <a href="URL">testo</a>). VIETATO usare Markdown (**, *, [testo](url)) o altri tag HTML (<br>, <ul>, <li>, <p>).
   - Suddividi per singolo indirizzo email e per categoria (Avvisi tecnici/Account, Musica/DistroKid, Finanza/Abbonamenti, Lavoro, Promo). Per gli account con 0 email scrivi "Nessuna nuova email".
   - Per OGNI email importante o operativa: mittente, oggetto, riassunto concreto di 2-3 righe (importi, date/scadenze, errori esatti, azioni richieste) e link cliccabile <a href="GMAIL_URL">🔗 Apri mail</a> usando ESATTAMENTE il campo "gmail_url" fornito in input.
   - Per le email promozionali/newsletter di bassa priorità: raggruppale in modo compatto (1 riga per voce).
2. "billing_items": estrai ogni abbonamento, bolletta, fattura, ricevuta d'ordine o rinnovo rilevato. Calcola "next_renewal_date" in formato YYYY-MM-DD usando la data odierna ({today_iso}) se c'è una scadenza relativa; se l'importo non compare nel testo imposta amount_eur=0.0 e segnalalo in "notes". Imposta is_recurring=false per estratti conto carta (es. Amex) o notifiche di addebito bancario generiche senza nome abbonamento/utenza.
3. "recommended_unsubscribes": seleziona SOLO dai candidati sopra le newsletter promozionali/inutili da cui conviene disiscriversi (max 8/giorno). Escludi sempre servizi transazionali o essenziali.
"""
    def _call():
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=DigestResponse,
            ),
        )
        if resp.parsed is not None:
            return resp.parsed.model_dump()
        return parse_json_text(resp.text, expect_array=False)

    return _call_with_retry(_call)



class PdfBillingExtract(BaseModel):
    amount_eur: float = 0.0
    next_renewal_date: str = ""
    billing_period: str = ""
    customer_code: str = ""
    notes: str = ""


def _find_pdf_for_billing_item(item, all_emails):
    """Trova l'email con allegato PDF piu pertinente per una voce billing."""
    acc = str(item.get("account", "")).strip().lower()
    service_tokens = [
        t for t in re.findall(r"[a-z0-9]{3,}", str(item.get("service", "")).lower())
        if t not in ("fattura", "bolletta", "linea", "fissa", "abbonamento", "ricevuta", "mensile", "annuale")
    ]
    best = None
    best_score = -1

    for e in all_emails:
        if acc and e.get("account", "").lower() != acc:
            continue
        pdfs = [
            a for a in (e.get("attachments") or [])
            if a.get("filename", "").lower().endswith(".pdf")
            or a.get("mime_type", "").lower() == "application/pdf"
        ]
        if not pdfs:
            continue

        haystack = f"{e.get('from', '')} {e.get('subject', '')} {pdfs[0].get('filename', '')}".lower()
        score = sum(2 for tok in service_tokens if tok in haystack)
        if any(k in haystack for k in ("fattur", "bollett", "invoice", "receipt", "scadenz")):
            score += 1
        if score > best_score:
            best_score = score
            best = (e, pdfs[0])

    return best if best_score >= 1 else None


def extract_billing_from_pdf(pdf_bytes, item):
    today_iso = datetime.date.today().isoformat()
    prompt = f"""
Analizza questo documento PDF (bolletta, fattura o ricevuta) relativo al servizio "{item.get('service', '')}".
Data odierna: {today_iso}.
Estrai con precisione:
- "amount_eur": totale da pagare in Euro come numero decimale (0.0 se non trovato).
- "next_renewal_date": data di scadenza pagamento o prossimo rinnovo in formato YYYY-MM-DD ("" se non presente).
- "billing_period": periodo di riferimento (es. "Novembre 2026").
- "customer_code": eventuale codice cliente / numero fattura sintetico.
- "notes": breve nota utile in 1 riga (max 100 caratteri).
"""
    def _call():
        resp = client.models.generate_content(
            model=MODEL,
            contents=[
                types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=PdfBillingExtract,
            ),
        )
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
                print(f"[!] PDF troppo grande ({len(pdf_bytes)} byte), salto: {pdf_att['filename']}")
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
                print(f"[PDF] Estratti dati per {item.get('service')}: {item.get('amount_eur')} EUR, scadenza {item.get('next_renewal_date')}")
        except Exception as e:
            print(f"[!] Errore estrazione PDF per {item.get('service')}: {e}")

    return enriched


# --- SOTTO-PROMPT 2: Confronto Prezzi Web ---
def run_subprompt_2_billing(billing_items):
    billing_rules = load_prompt_guidelines("billing_guidelines")
    prompt = f"""
Hai trovato questi abbonamenti, bollette, fatture o rinnovi nelle email dell'utente:
{json.dumps(billing_items, ensure_ascii=False)}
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
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(tools=[{"google_search": {}}]),
        )
        return resp.text.strip()

    return _call_with_retry(_call)


# --- SOTTO-PROMPT 3: Curatori Spotify + Email ---
def run_subprompt_3_curators(release, excluded_emails):
    promo_name = release["promo_card"]["filename"] if release["promo_card"] else "Nessuna Promo Card allegata"
    channel_key = "itphonk" if release["artist"] == "ItPhonk" else "spim"
    curator_rules = load_prompt_guidelines("curator_guidelines", channel_key)

    prompt = f"""
È stata pubblicata una nuova uscita su Spotify via DistroKid:
- Artista: {release['artist']}
- Titolo: {release['title']}
- Link Spotify: {release['spotify_url']}
- Genere: {release['genre']}
- Promo Card da allegare: {promo_name}
{curator_rules}
BLACKLIST CURATORI GIÀ CONSIGLIATI NEGLI ULTIMI 30 GIORNI (VIETATO PROPORLI):
{json.dumps(excluded_emails, ensure_ascii=False)}

Compito:
1. Usa Google Search per trovare 2 o 3 curatori di playlist Spotify attive e pertinenti per questo genere con indirizzo email pubblico verificato di submission e nome esatto della playlist.
   - SCARTA rigorosamente qualsiasi email presente nella blacklist.
   - SCARTA piattaforme/servizi a pagamento o payola (es. SubmitHub, Groover, PlaylistPush, agenzie che vendono placement garantiti) ed email generiche non legate a submission (noreply@, support@).
2. Per ciascun curatore prepara un'email individuale in inglese naturale e diretto (90-120 parole max):
   - Oggetto: cita il nome esatto della playlist + artista e titolo.
   - Corpo: 1 frase di aggancio sul mood/energia del brano coerente con la playlist, link Spotify in evidenza e (se la Promo Card è presente) breve cenno che è allegata.
   - Firma: "Imerio ({release['artist']})".

Restituisci ESCLUSIVAMENTE un array JSON valido di 2-3 oggetti con queste chiavi esatte:
"curator_name", "playlist_name", "to_email", "subject", "body".
"""
    def _call():
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(tools=[{"google_search": {}}]),
        )
        return parse_json_text(resp.text, expect_array=True)

    return _call_with_retry(_call)

def main():
    all_emails = []
    for acc, token in ACCOUNTS:
        try:
            emails = fetch_unread_last_24h(acc, token)
            all_emails.extend(emails)
            print(f"[{acc}] Trovate {len(emails)} email non lette (24h).")
        except Exception as e:
            print(f"[!] Errore lettura {acc}: {e}")

    pending_unsubs = load_json(PENDING_UNSUBS_FILE, [])
    unsub_candidates = collect_unsubscribe_candidates(all_emails, pending_unsubs)

    # 1. Resoconto principale + selezione disiscrizioni (0 token se nessuna email non letta)
    if all_emails:
        digest_data = run_subprompt_1_digest(all_emails, unsub_candidates)
    else:
        digest_data = {
            "digest_html": "Nessuna nuova email non letta nelle ultime 24 ore su tutte e 4 le caselle.",
            "billing_items": [],
            "recommended_unsubscribes": [],
        }
    today_str = datetime.datetime.now().strftime("%d/%m/%Y")
    send_telegram_html(f"📬 <b>Resoconto Gmail — {today_str}</b>\n\n{digest_data.get('digest_html', 'Nessun dato.')}")

    # 2. Confronto prezzi (solo se ci sono bollette/abbonamenti)
    billing_items = digest_data.get("billing_items", [])
    if billing_items:
        try:
            pdf_count = enrich_billing_items_from_pdfs(billing_items, all_emails)
            if pdf_count:
                print(f"[PDF] Arricchite {pdf_count} voci billing da allegati PDF.")
        except Exception as e:
            print(f"[!] Errore arricchimento PDF billing: {e}")
        billing_html = run_subprompt_2_billing(billing_items)
        send_telegram_html(f"💶 <b>Confronto Prezzi &amp; Alternative</b>\n\n{billing_html}")

    # 2b. Scadenzario abbonamenti (upsert + alert 5 giorni prima)
    subscriptions = load_json(SUBSCRIPTIONS_FILE, [])
    subs_changed = False
    if subscriptions_tracker.advance_expired_renewals(subscriptions):
        subs_changed = True
    if billing_items and subscriptions_tracker.upsert_subscriptions(subscriptions, billing_items):
        subs_changed = True
    if subscriptions_tracker.check_upcoming_renewals(subscriptions, send_telegram_html, days_ahead=5):
        subs_changed = True
    if subs_changed:
        save_json(SUBSCRIPTIONS_FILE, subscriptions)
        print("Aggiornato subscriptions.json.")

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

    # 3b. CRM Curatori: rileva risposte + follow-up a 7 giorni
    curators_history = load_json(CURATORS_HISTORY_FILE, [])
    pending_emails = load_json(PENDING_EMAILS_FILE, [])
    crm_changed = False
    try:
        if curator_crm.process_curator_replies(
            all_emails, curators_history, pending_emails, client, MODEL, send_telegram_html
        ):
            crm_changed = True
        if curator_crm.propose_7day_followups(
            pending_emails, curators_history, client, MODEL, send_telegram_html
        ):
            crm_changed = True
    except Exception as e:
        print(f"[!] Errore CRM curatori: {e}")

    if crm_changed:
        save_json(CURATORS_HISTORY_FILE, curators_history)
        save_json(PENDING_EMAILS_FILE, pending_emails)

    # 4. DistroKid Spotify (ricerca dedicata 7gg anche se gia lette + non lette 24h)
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
            print(f"[!] Errore ricerca DistroKid su {acc}: {e}")

    releases = detect_distrokid_spotify(distrokid_pool)
    if not releases:
        print("Nessuna uscita DistroKid su Spotify trovata (ultimi 7 giorni).")
        return

    dk_state = load_json(DISTROKID_PROCESSED_FILE, {})
    if not isinstance(dk_state, dict):
        dk_state = {}
    dk_state_changed = False

    legacy_processed_urls = {
        item.get("spotify_url") for item in pending_emails if item.get("spotify_url")
    }
    for rel in releases:
        surl = rel["spotify_url"]
        entry = dk_state.setdefault(surl, {
            "title": rel["title"],
            "artist": rel["artist"],
            "detected_at": int(time.time()),
        })
        if surl in legacy_processed_urls:
            entry.setdefault("curators_proposed", True)
            entry.setdefault("buffer_relaunched", True)

    # 4a. Aggiornamento automatico link Spotify nelle descrizioni YouTube (da history.json)
    yt_targets = [r for r in releases if not dk_state[r["spotify_url"]].get("youtube_synced")]
    if yt_targets:
        try:
            music_history = load_json(HISTORY_FILE, [])
            if youtube_spotify_sync.sync_releases_to_youtube(yt_targets, music_history, send_telegram_html):
                save_json(HISTORY_FILE, music_history)
                print("Aggiornato history.json con i link Spotify sincronizzati su YouTube.")
            synced_urls = {h.get("spotify_url") for h in music_history if h.get("yt_spotify_synced") and h.get("spotify_url")}
            for r in yt_targets:
                if r["spotify_url"] in synced_urls:
                    dk_state[r["spotify_url"]]["youtube_synced"] = True
                    dk_state_changed = True
        except Exception as e:
            print(f"[!] Errore sync YouTube-Spotify: {e}")

    # 4b. Rilancio automatico su Buffer (Instagram + Threads) con Promo Card DistroKid
    tokens_map = {acc.lower(): tok for acc, tok in ACCOUNTS if tok}
    already_buf = legacy_processed_urls | {u for u, st in dk_state.items() if st.get("buffer_relaunched")}
    for rel in releases:
        surl = rel["spotify_url"]
        if surl in already_buf:
            continue
        try:
            posted = buffer_spotify_relaunch.relaunch_releases_on_buffer(
                [rel],
                already_buf,
                get_gmail_service,
                tokens_map,
                send_telegram_fn=send_telegram_html,
            )
            if posted > 0:
                dk_state[surl]["buffer_relaunched"] = True
                dk_state_changed = True
                already_buf.add(surl)
        except Exception as e:
            print(f"[!] Errore rilancio Spotify su Buffer per {rel['title']}: {e}")
            send_telegram_html(
                f"⚠️ <b>Rilancio Buffer fallito per {html.escape(rel['title'])}</b>: <code>{html.escape(str(e)[:180])}</code>"
            )

    # 4c. Ricerca Curatori Spotify + Bozza Email su Telegram
    cutoff = time.time() - (30 * 86400)
    excluded = sorted({
        item["to_email"].strip().lower()
        for item in curators_history
        if item.get("timestamp", 0) >= cutoff and item.get("to_email")
    })

    for rel in releases:
        surl = rel["spotify_url"]
        if dk_state[surl].get("curators_proposed"):
            print(f"Curatori già proposti in precedenza: {rel['title']} ({surl})")
            continue

        try:
            proposals = run_subprompt_3_curators(rel, excluded) or []
        except Exception as e:
            print(f"[!] Errore ricerca curatori per {rel['title']}: {e}")
            send_telegram_html(
                f"⚠️ <b>Nuova uscita Spotify rilevata</b> (<b>{html.escape(rel['title'])}</b> — {html.escape(rel['artist'])}), "
                f"ma la ricerca curatori è fallita: <code>{html.escape(str(e)[:180])}</code>"
            )
            continue

        ts = int(time.time())
        sent_for_rel = 0
        for idx, p in enumerate(proposals, start=1):
            to_email = str(p.get("to_email", "")).strip().lower()
            if not to_email or to_email in excluded:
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
            msg = (
                f"🎧 <b>Proposta Email Curatore ({html.escape(rel['artist'])})</b>\n"
                f"📤 <b>Da:</b> <code>{html.escape(rel['sender_account'])}</code>\n"
                f"👤 <b>A:</b> {html.escape(record['curator_name'])} (<code>{html.escape(to_email)}</code>)\n"
                f"🎵 <b>Playlist:</b> {html.escape(record['playlist_name'])}\n"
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
            dk_state[surl]["curators_proposed"] = True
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
    print("Aggiornati curators_history.json, pending_emails.json e distrokid_processed.json.")


if __name__ == "__main__":
    main()
