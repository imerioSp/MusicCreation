import json
import os
import re
import time
import requests
from google import genai
from google.genai import types

GOOGLE_API_KEY = os.environ["GOOGLE_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
HISTORY_FILE = "history.json"

client = genai.Client(api_key=GOOGLE_API_KEY)

def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2, ensure_ascii=False)

def parse_json_response(text):
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)

def generate_new_ideas(history):
    approved = [f"{h.get('channel', '')} - {h['title']} ({h['genre']})" for h in history if h.get("status") == "approved"]
    rejected = [f"{h.get('channel', '')} - {h['title']} ({h['genre']})" for h in history if h.get("status") == "rejected"]
    all_titles = [h["title"] for h in history]

    prompt = f"""
Fai un'analisi di mercato dei trend più cercati su YouTube e Spotify nelle ultime 24 ore, calibrata sui formati più performanti dei progetti AI "spim ai project" e "ItPhonk", strutturata in 3 blocchi operativi:

1) SPOTIFY & YOUTUBE — ITPHONK (Canale Phonk/Funk) — Benchmark vincente: "Ciao sono Enrico Papi Funk":
   - PRIORITÀ MASSIMA: tormentoni TV italiani, frasi cult, clip virali e meme italiani trasformabili in tracce Brazilian Funk / Italian Phonk con hook vocale riconoscibile nei primi 3 secondi e forte conversione da TikTok/Shorts a Spotify.
   - SECONDO FILONE: slang e meme globali Gen-Z/TikTok adatti a Funk/Phonk (es. trend vocali brevi e ripetitivi).
   - TERZO FILONE: Drift Phonk / Brazilian Phonk strumentale (~140-150 BPM) legato a lanci gaming, auto, anime e cinema.
   Indica il gancio vocale/concept, BPM/stile (Funk vs Drift Phonk), titolo SEO esatto (es. "[Nome Meme] Funk / Phonk") e priorità.

2) SPOTIFY — SPIM AI PROJECT (Canale Generalista Meme & Trends) — Benchmark vincente: "Chicken Potato":
   - PRIORITÀ MASSIMA: meme assurdi, tormentoni food/nonsense/brainrot e catchphrase virali semplicissime e ripetitive (internazionali o italiane) trasformabili in brani brevi, ultra-orecchiabili (Dance/EDM/Hard Techno/Glitchcore/Eurodance) con titolo identico alla query cercata dagli utenti su TikTok e Spotify.
   - Evita trend già coperti nel catalogo, segnala la finestra temporale residua e il potenziale di superare rapidamente i 1.000 ascolti organici.

3) YOUTUBE — TRADUZIONI MULTILINGUA (spim ai project) — Benchmark vincente: "Sigma Boy" in IT e CS:
   - Individua canzoni virali e hit emergenti (soprattutto pop/dance/TikTok hit non anglofone o con ritornelli immediati) da tradurre e adattare con AI in italiano (IT), ceco (CS), spagnolo (ES), inglese (EN), tedesco (DE) e francese (FR).
   - Valuta la saturazione per ciascuna lingua dando massima priorità a italiano e ceco e segnalando eventuali mercati europei bonus a bassissima concorrenza (es. albanese, greco, polacco). Proponi titolo SEO multilingua e abbinamento Short + video completo.

MEMORIA STORICA (rispettala rigorosamente):
- Titoli/temi già usati (NON RIPETERLI): {json.dumps(all_titles, ensure_ascii=False)}
- Idee APPROVATE dall'utente (segui questo stile/vibe): {json.dumps(approved, ensure_ascii=False)}
- Idee SCARTATE dall'utente (evita questo stile): {json.dumps(rejected, ensure_ascii=False)}

Restituisci ESCLUSIVAMENTE un array JSON valido con ESATTAMENTE 3 oggetti (uno per blocco: 1 per ItPhonk, 1 per spim ai project, 1 per Traduzioni Multilingua).
Ogni oggetto deve avere queste chiavi esatte:
- "channel": "ItPhonk" oppure "spim ai project" oppure "spim ai project (Traduzioni)"
- "priority": "ALTA" | "MEDIA" | "BASSA"
- "title": titolo SEO esatto proposto
- "summary": analisi sintetica in italiano (gancio vocale/concept, BPM, finestra temporale o saturazione lingue/mercati bonus e strategia Short+video)
- "prompt": prompt musicale dettagliato in inglese pronto per la generazione della traccia
- "genre": genere musicale (per ItPhonk includi sempre la parola "Phonk", es. "Brazilian Phonk / Funk"; per spim ai project es. "Eurodance / Meme Dance" o "Pop / Dance")
- "market": lingua o dialetto/mercato principale (es. "Italian", "Czech", "English")
"""

    resp = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[{"google_search": {}}],
        ),
    )
    return parse_json_response(resp.text)

def send_to_telegram(idea):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    channel = idea.get("channel", "AI Music")
    priority = idea.get("priority", "MEDIA")
    emoji = "🔥" if "itphonk" in channel.lower() else ("🌍" if "traduzioni" in channel.lower() else "🎵")

    text = (
        f"{emoji} *{channel}* | Priorità: *{priority}*\n\n"
        f"*Titolo SEO:* {idea['title']}\n"
        f"*Genere:* {idea['genre']} | *Mercato:* {idea['market']}\n\n"
        f"{idea['summary']}\n\n"
        f"_Prompt:_ `{idea['prompt'][:250]}...`"
    )
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ Approva e Genera", "callback_data": f"approve:{idea['id']}"},
                {"text": "❌ Scarta", "callback_data": f"reject:{idea['id']}"}
            ]]
        }
    }
    r = requests.post(url, json=payload)
    r.raise_for_status()

def main():
    history = load_history()
    new_ideas = generate_new_ideas(history)
    ts = int(time.time())

    for idx, idea in enumerate(new_ideas, start=1):
        idea["id"] = f"{ts}_{idx}"
        idea["status"] = "proposed"
        send_to_telegram(idea)
        history.append(idea)

    save_history(history)
    print(f"Inviate {len(new_ideas)} idee su Telegram e salvate in {HISTORY_FILE}.")

if __name__ == "__main__":
    main()
