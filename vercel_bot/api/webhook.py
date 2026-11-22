import base64
import json
import os
from http.server import BaseHTTPRequestHandler
import requests

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "")

OWNER = "imerioSp"
REPO = "MusicCreation"
HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/history.json"
DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/run_agent.yml/dispatches"

GH_HEADERS = {
    "Authorization": f"Bearer {GITHUB_TOKEN}",
    "Accept": "application/vnd.github+json",
}


def tg_post(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    requests.post(url, json=payload, timeout=10)


def resolve_artist_name(idea):
    raw = str(
        idea.get("artist_name")
        or idea.get("artist")
        or idea.get("channel")
        or ""
    ).strip().lower()
    return "ItPhonk" if "itphonk" in raw else "spim ai project"


def update_history_and_get_idea(idea_id, new_status):
    r = requests.get(HISTORY_URL, headers=GH_HEADERS, timeout=10)
    r.raise_for_status()
    data = r.json()
    sha = data["sha"]
    history = json.loads(base64.b64decode(data["content"]).decode("utf-8"))

    target_idea = None
    for item in history:
        if item.get("id") == idea_id:
            item["status"] = new_status
            target_idea = item
            break

    if not target_idea:
        return None

    encoded = base64.b64encode(
        json.dumps(history, indent=2, ensure_ascii=False).encode("utf-8")
    ).decode("utf-8")
    put_payload = {
        "message": f"Mark idea {idea_id} as {new_status}",
        "content": encoded,
        "sha": sha,
        "branch": "main",
    }
    put_r = requests.put(HISTORY_URL, headers=GH_HEADERS, json=put_payload, timeout=10)
    put_r.raise_for_status()
    return target_idea


def trigger_music_workflow(idea):
    artist_name = resolve_artist_name(idea)
    payload = {
        "ref": "main",
        "inputs": {
            "prompt": idea["prompt"],
            "genre": idea["genre"],
            "market": idea["market"],
            "artist_name": artist_name,
        },
    }
    r = requests.post(DISPATCH_URL, headers=GH_HEADERS, json=payload, timeout=10)
    return r.status_code == 204, artist_name


def handle_callback(call):
    call_id = call["id"]
    user_id = str(call.get("from", {}).get("id", ""))
    chat_id = call["message"]["chat"]["id"]
    message_id = call["message"]["message_id"]

    if ALLOWED_USER_ID and user_id != str(ALLOWED_USER_ID):
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Non autorizzato."})
        return

    action, idea_id = call["data"].split(":", 1)
    new_status = "approved" if action == "approve" else "rejected"

    try:
        idea = update_history_and_get_idea(idea_id, new_status)
        if not idea:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea non trovata in history.json."})
            return

        if action == "approve":
            ok, artist_name = trigger_music_workflow(idea)
            if ok:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Workflow avviato!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"🚀 *Avviata generazione per:* {idea['title']}\n🎤 *Canale:* {artist_name}",
                    "parse_mode": "Markdown",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio GitHub Actions."})
        else:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea scartata e salvata in memoria."})
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": f"🗑️ *Scartata:* {idea['title']}",
                "parse_mode": "Markdown",
            })
    except Exception as e:
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot webhook attivo!")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        try:
            update = json.loads(body.decode("utf-8"))
            if "callback_query" in update:
                handle_callback(update["callback_query"])
        except Exception:
            pass

        # Risponde sempre 200 OK così Telegram non riprova all'infinito
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
