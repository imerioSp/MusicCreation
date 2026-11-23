import base64
import datetime
import html
import json
import os
import re
import time
import requests
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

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


def parse_json_text(text):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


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


def extract_body_and_attachments(payload):
    body_text = ""
    attachments = []

    def walk(part):
        nonlocal body_text
        mime = part.get("mimeType", "")
        filename = part.get("filename", "")
        body = part.get("body", {})
        if filename and body.get("attachmentId"):
            attachments.append({
                "filename": filename,
                "attachment_id": body["attachmentId"],
                "mime_type": mime,
            })
        elif mime == "text/plain" and body.get("data") and not body_text:
            body_text = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
        elif mime == "text/html" and body.get("data") and not body_text:
            raw_html = base64.urlsafe_b64decode(body["data"]).decode("utf-8", errors="ignore")
            body_text = re.sub(r"<[^>]+>", " ", raw_html)
        for sub in part.get("parts", []):
            walk(sub)

    walk(payload)
    return re.sub(r"\s+", " ", body_text).strip(), attachments


def fetch_unread_last_24h(account_email, refresh_token):
    if not refresh_token:
        return []
    service = get_gmail_service(refresh_token)
    res = service.users().messages().list(
        userId="me", q="is:unread newer_than:1d", maxResults=40
    ).execute()
    msgs = res.get("messages", [])
    results = []
    for m in msgs:
        full = service.users().messages().get(userId="me", id=m["id"], format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
        body_text, attachments = extract_body_and_attachments(full.get("payload", {}))
        results.append({
            "account": account_email,
            "message_id": m["id"],
            "from": headers.get("from", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "snippet": full.get("snippet", ""),
            "body": body_text[:1500],
            "attachments": attachments,
        })
    return results


def detect_distrokid_spotify(all_emails):
    releases = []
    promo_cards = []
    for e in all_emails:
        if "distrokid.com" not in e["from"].lower():
            continue
        for att in e["attachments"]:
            if att["filename"].lower().endswith((".jpg", ".jpeg", ".png")):
                promo_cards.append({
                    "account": e["account"],
                    "message_id": e["message_id"],
                    "subject": e["subject"],
                    "filename": att["filename"],
                    "attachment_id": att["attachment_id"],
                })

    for e in all_emails:
        if "distrokid.com" not in e["from"].lower():
            continue
        subj = e["subject"]
        body = e["body"]
        if "spotify" not in subj.lower() and "spotify" not in body.lower():
            continue
        url_match = re.search(r"https://open\.spotify\.com/(?:album|track)/[A-Za-z0-9]+", body)
        if not url_match:
            continue

        artist_m = re.search(r"(?:Artista|Artist)\s*:\s*([^\n\*]+)", body, re.IGNORECASE)
        title_m = re.search(r"(?:Titolo dell'album|Album title|Title)\s*:\s*([^\n\*]+)", body, re.IGNORECASE)
        artist = artist_m.group(1).strip() if artist_m else "spim ai project"
        title = title_m.group(1).strip() if title_m else subj
        is_itphonk = "itphonk" in artist.lower()

        matched_card = None
        for pc in promo_cards:
            if title.lower()[:12] in pc["subject"].lower() or title.lower()[:12] in pc["filename"].lower():
                matched_card = pc
                break

        releases.append({
            "source_account": e["account"],
            "sender_account": "itphonk0@gmail.com" if is_itphonk else "spimaiproject@gmail.com",
            "artist": "ItPhonk" if is_itphonk else "spim ai project",
            "genre": "Phonk / Brazilian Funk / Drift Phonk" if is_itphonk else "Dance / EDM / Eurodance / Hard Techno / Glitchcore",
            "title": title,
            "spotify_url": url_match.group(0),
            "promo_card": matched_card,
        })
    return releases


def send_telegram_html(text, reply_markup=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)]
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
            # Fallback testo semplice se HTML ha tag malformati
            payload.pop("parse_mode", None)
            requests.post(url, json=payload, timeout=15)


# --- SOTTO-PROMPT 1: Triage & Resoconto ---
def run_subprompt_1_digest(all_emails):
    compact = [
        {
            "account": e["account"],
            "from": e["from"],
            "subject": e["subject"],
            "snippet": e["snippet"][:200],
        }
        for e in all_emails
    ]
    prompt = f"""
Sei un assistente esecutivo. Analizza le email non lette delle ultime 24 ore provenienti dalle 4 caselle Gmail dell'utente:
{json.dumps(compact, ensure_ascii=False)}

Restituisci ESCLUSIVAMENTE un oggetto JSON valido con queste 2 chiavi:
1. "digest_html": resoconto ordinato e sintetico in italiano, formattato in HTML compatibile con Telegram (usa SOLO <b>, <i>, <code>), suddiviso per singolo indirizzo email e per categoria (Musica/DistroKid, Avvisi tecnici/Account, Lavoro, Finanza/Abbonamenti, Promo). Per gli account con 0 email scrivi brevemente "Nessuna nuova email".
2. "billing_items": lista di oggetti per eventuali abbonamenti, bollette, fatture, ricevute d'ordine o rinnovi rilevati (chiavi: "account", "service", "amount", "frequency", "notes"). Se non ce ne sono, restituisci [].
"""
    resp = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return parse_json_text(resp.text)


# --- SOTTO-PROMPT 2: Confronto Prezzi Web ---
def run_subprompt_2_billing(billing_items):
    prompt = f"""
Hai trovato questi abbonamenti, bollette, fatture o rinnovi nelle email dell'utente:
{json.dumps(billing_items, ensure_ascii=False)}

Usa Google Search per verificare i prezzi aggiornati sul mercato italiano/europeo di servizi alternativi equivalenti più economici.
Restituisci un confronto compatto in italiano in HTML compatibile con Telegram (usa SOLO <b>, <i>, <code>), evidenziando per ogni voce: costo attuale, 2-3 alternative più economiche, risparmio stimato e un consiglio pratico in 1 riga.
"""
    resp = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(tools=[{"google_search": {}}]),
    )
    return resp.text.strip()


# --- SOTTO-PROMPT 3: Curatori Spotify + Email ---
def run_subprompt_3_curators(release, excluded_emails):
    promo_name = release["promo_card"]["filename"] if release["promo_card"] else "Nessuna Promo Card allegata"
    prompt = f"""
È stata pubblicata una nuova uscita su Spotify via DistroKid:
- Artista: {release['artist']}
- Titolo: {release['title']}
- Link Spotify: {release['spotify_url']}
- Genere: {release['genre']}
- Promo Card da allegare: {promo_name}

BLACKLIST CURATORI GIÀ CONSIGLIATI NEGLI ULTIMI 30 GIORNI (VIETATO PROPORLI):
{json.dumps(excluded_emails, ensure_ascii=False)}

Compito:
1. Usa Google Search per trovare 2 o 3 curatori di playlist Spotify grandi e pertinenti per questo genere con indirizzo email pubblico verificato di submission e nome esatto della playlist. Scarta rigorosamente qualsiasi email presente nella blacklist.
2. Per ciascun curatore prepara un'email individuale in inglese naturale e conciso, citando il nome esatto della playlist nell'oggetto, includendo il link Spotify e (se la Promo Card è presente) menzionando che la Promo Card è allegata. Firma come "Imerio ({release['artist']})".

Restituisci ESCLUSIVAMENTE un array JSON valido di 2-3 oggetti con queste chiavi esatte:
"curator_name", "playlist_name", "to_email", "subject", "body".
"""
    resp = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(tools=[{"google_search": {}}]),
    )
    return parse_json_text(resp.text)


def main():
    all_emails = []
    for acc, token in ACCOUNTS:
        try:
            emails = fetch_unread_last_24h(acc, token)
            all_emails.extend(emails)
            print(f"[{acc}] Trovate {len(emails)} email non lette (24h).")
        except Exception as e:
            print(f"[!] Errore lettura {acc}: {e}")

    # 1. Resoconto principale
    digest_data = run_subprompt_1_digest(all_emails)
    today_str = datetime.datetime.now().strftime("%d/%m/%Y")
    send_telegram_html(f"📬 <b>Resoconto Gmail — {today_str}</b>\n\n{digest_data.get('digest_html', 'Nessun dato.')}")

    # 2. Confronto prezzi (solo se ci sono bollette/abbonamenti)
    billing_items = digest_data.get("billing_items", [])
    if billing_items:
        billing_html = run_subprompt_2_billing(billing_items)
        send_telegram_html(f"💶 <b>Confronto Prezzi &amp; Alternative</b>\n\n{billing_html}")

    # 3. DistroKid Spotify -> Curatori + Pulsanti Telegram
    releases = detect_distrokid_spotify(all_emails)
    if not releases:
        print("Nessuna nuova uscita DistroKid su Spotify nelle ultime 24h.")
        return

    curators_history = load_json(CURATORS_HISTORY_FILE, [])
    pending_emails = load_json(PENDING_EMAILS_FILE, [])

    cutoff = time.time() - (30 * 86400)
    excluded = sorted({
        item["to_email"].strip().lower()
        for item in curators_history
        if item.get("timestamp", 0) >= cutoff and item.get("to_email")
    })

    for rel in releases:
        proposals = run_subprompt_3_curators(rel, excluded)
        ts = int(time.time())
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

    save_json(CURATORS_HISTORY_FILE, curators_history)
    save_json(PENDING_EMAILS_FILE, pending_emails)
    print("Aggiornati curators_history.json e pending_emails.json.")


if __name__ == "__main__":
    main()
