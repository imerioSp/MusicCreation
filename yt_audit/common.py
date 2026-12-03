from core_utils import load_json, save_json
import os
import re
from datetime import datetime, timezone

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from state_paths import state_path
from yt_audit.description import sanitize_youtube_description

PROPOSALS_FILE = state_path("yt_audit_proposals.json")
HISTORY_FILE = state_path("yt_audit_history.json")
PROMPTS_FILE = state_path("yt_audit_prompts.json")
PREVIEWS_DIR = "yt_audit_previews"


def days_since(iso_str):
    if not iso_str:
        return 30.0
    try:
        dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(1.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    except Exception:
        return 30.0


def get_youtube_service(channel_key):
    token_env = "YT_REFRESH_TOKEN_ITPHONK" if channel_key == "itphonk" else "YT_REFRESH_TOKEN_SPIM"
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get(token_env)
    if not all([client_id, client_secret, refresh_token]):
        print(f"[!] Credenziali mancanti per {channel_key} ({token_env}).")
        return None
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=None,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def sanitize_title(title: str) -> str:
    cleaned = re.sub(r"[<>]", "", str(title or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100]


def sanitize_description(description: str, original_description: str = "") -> str:
    """Wrapper retrocompatibile della utility condivisa ``sanitize_youtube_description``."""
    return sanitize_youtube_description(
        description,
        original_description=original_description,
        preserve_links=bool(original_description),
    )


def sanitize_tags(tags, max_total_chars: int = 480, max_count: int = 25) -> list[str]:
    """Rispetta il limite YouTube di 500 caratteri totali (inclusi separatori/virgolette) e rimuove caratteri vietati."""
    result = []
    seen = set()
    total_chars = 0
    for raw in tags or []:
        t = re.sub(r"[<>]", "", str(raw or "").lstrip("#")).strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        # YouTube conta le virgolette attorno ai tag con spazi + la virgola separatrice
        cost = len(t) + (2 if " " in t else 0) + (1 if result else 0)
        if total_chars + cost > max_total_chars:
            continue
        seen.add(key)
        result.append(t)
        total_chars += cost
        if len(result) >= max_count:
            break
    return result


def tg_post_safe(token: str, method: str, payload=None, files=None, data=None):
    """Invia a Telegram con fallback automatico senza parse_mode se Telegram rifiuta l'HTML."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    r = requests.post(url, json=payload, files=files, data=data, timeout=25)
    if r.status_code == 400 and ((payload and payload.get("parse_mode")) or (data and data.get("parse_mode"))):
        if payload:
            fallback = dict(payload)
            fallback.pop("parse_mode", None)
            r = requests.post(url, json=fallback, timeout=25)
        elif data:
            fallback_data = dict(data)
            fallback_data.pop("parse_mode", None)
            if files:
                for fobj in files.values():
                    if hasattr(fobj, "seek"):
                        fobj.seek(0)
            r = requests.post(url, files=files, data=fallback_data, timeout=25)
    r.raise_for_status()
    return r.json()
