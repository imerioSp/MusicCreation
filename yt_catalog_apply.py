import html
import json
import os
from datetime import datetime, timezone

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
TARGET_ID = os.environ.get("TARGET_ID", "").strip()
APPLY_MODE = os.environ.get("APPLY_MODE", "all").strip()

PROPOSALS_FILE = "yt_audit_proposals.json"
HISTORY_FILE = "yt_audit_history.json"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def get_youtube_service(channel_key):
    token_env = "YT_REFRESH_TOKEN_ITPHONK" if channel_key == "itphonk" else "YT_REFRESH_TOKEN_SPIM"
    creds = Credentials(
        token=None,
        refresh_token=os.environ[token_env],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube"],
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def apply_single(p, mode):
    yt = get_youtube_service(p["channel"])
    video_id = p["video_id"]
    new = p["proposed"]
    applied_parts = []

    if mode in ("all", "meta"):
        cur_resp = yt.videos().list(part="snippet,status", id=video_id).execute()
        items = cur_resp.get("items", [])
        if not items:
            raise RuntimeError(f"Video {video_id} non trovato.")
        snippet = items[0]["snippet"]
        status = items[0]["status"]

        snippet["title"] = new["new_title"][:100]
        snippet["description"] = new["new_description"][:5000]
        snippet["tags"] = [t.lstrip("#") for t in new["new_tags"]][:25]
        snippet["categoryId"] = str(new.get("category_id") or "10")
        if new.get("default_language"):
            snippet["defaultLanguage"] = new["default_language"]
        if new.get("default_audio_language"):
            snippet["defaultAudioLanguage"] = new["default_audio_language"]

        status_body = {
            "privacyStatus": status.get("privacyStatus", "public"),
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
        }
        yt.videos().update(
            part="snippet,status",
            body={"id": video_id, "snippet": snippet, "status": status_body},
        ).execute()
        applied_parts.append("SEO+Config")

    thumb_path = p.get("preview_thumb_path")
    if mode in ("all", "thumb") and thumb_path and os.path.exists(thumb_path):
        media = MediaFileUpload(thumb_path, mimetype="image/jpeg")
        yt.thumbnails().set(videoId=video_id, media_body=media).execute()
        applied_parts.append("Copertina")

    if thumb_path and os.path.exists(thumb_path):
        os.remove(thumb_path)

    return applied_parts


def main():
    proposals = load_json(PROPOSALS_FILE, [])
    history = load_json(HISTORY_FILE, [])

    if APPLY_MODE == "batch_all":
        targets = [p for p in proposals if p.get("batch_id") == TARGET_ID and p.get("status") == "approved_batch"]
        effective_mode = "all"
    else:
        targets = [p for p in proposals if p.get("id") == TARGET_ID]
        effective_mode = APPLY_MODE

    results = []
    for p in targets:
        try:
            parts = apply_single(p, effective_mode)
            p["status"] = f"applied_{effective_mode}"
            history.append({
                "proposal_id": p["id"],
                "channel": p["channel"],
                "video_id": p["video_id"],
                "applied_mode": effective_mode,
                "applied_parts": parts,
                "prompt_version": p.get("prompt_version", 1),
                "applied_at": datetime.now(timezone.utc).isoformat(),
                "views_before": p["current"]["views"],
                "views_per_day_before": p["current"]["views_per_day"],
                "evaluated": False,
            })
            results.append(f"✅ https://youtu.be/{p['video_id']} ({' + '.join(parts)})")
        except Exception as e:
            p["status"] = "error"
            results.append(f"❌ {p['video_id']}: {html.escape(str(e)[:150])}")

    save_json(PROPOSALS_FILE, proposals)
    save_json(HISTORY_FILE, history)

    if results:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "🛠️ <b>Ottimizzazioni YouTube applicate:</b>\n" + "\n".join(results),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )


if __name__ == "__main__":
    main()
