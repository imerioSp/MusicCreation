import json
import os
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

def generate_new_ideas(history):
    approved = [h["title"] + " (" + h["genre"] + ")" for h in history if h.get("status") == "approved"]
    rejected = [h["title"] + " (" + h["genre"] + ")" for h in history if h.get("status") == "rejected"]
    all_titles = [h["title"] for h in history]

    prompt = f"""
Genera 3 nuove idee per tracce virali (Phonk, Brazilian Funk, Meme Dance/EDM) per TikTok/YouTube Shorts.

MEMORIA STORICA:
- Titoli/temi già usati (NON RIPETERLI): {json.dumps(all_titles, ensure_ascii=False)}
- Idee APPROVATE dall'utente (segui questo stile/vibe): {json.dumps(approved, ensure_ascii=False)}
- Idee SCARTATE dall'utente (evita questo stile): {json.dumps(rejected, ensure_ascii=False)}

Restituisci ESCLUSIVAMENTE un array JSON valido con 3 oggetti, ciascuno con queste chiavi esatte:
- "title": titolo breve e memorabile
- "summary": breve spiegazione in italiano dell'idea (1-2 frasi)
- "prompt": prompt musicale dettagliato in inglese pronto per la generazione
- "genre": genere musicale (es. "Phonk", "Brazilian Funk", "Hard Techno")
- "market": lingua o dialetto/regione di riferimento (es. "Italian", "Veneto", "Napoletano", "Siciliano")
"""

    resp = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json"
        ),
    )
    return json.loads(resp.text)

def send_to_telegram(idea):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    text = (
        f"🎵 *Nuova Idea Virale*\n\n"
        f"*Titolo:* {idea['title']}\n"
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
