"""Sincronizzazione dei dati tra YouTube e Spotify."""

import channels
import difflib
import html
import os
import re
import unicodedata
import urllib.parse
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

YT_SCOPES = ["https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.force-ssl"]


def _is_spotify_url(url):
    try:
        parsed = urllib.parse.urlparse(url)
        return parsed.scheme in {"http", "https"} and parsed.hostname == "open.spotify.com"
    except ValueError:
        return False


def normalize_title(text):
    """Normalizza un titolo rimuovendo accenti, suffissi comuni e punteggiatura."""
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    s = s.lower()
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def is_same_channel(release_artist, history_item):
    rel_channel_b = channels.is_b(release_artist or "")
    hist_raw = str(
        history_item.get("channel")
        or history_item.get("artist")
        or history_item.get("artist_name")
        or ""
    ).lower()
    hist_channel_b = channels.is_b(hist_raw)
    return rel_channel_b == hist_channel_b


def find_matching_history_item(release, history):
    """Trova il brano corrispondente in history.json con youtube_video_ids valorizzati."""
    target_norm = normalize_title(release.get("title", ""))
    if not target_norm:
        return None

    best_item = None
    best_score = 0.0

    for item in reversed(history):
        vids = item.get("youtube_video_ids") or []
        if not vids:
            continue
        if not is_same_channel(release.get("artist"), item):
            continue

        cand_norm = normalize_title(item.get("title", ""))
        if not cand_norm:
            continue

        if cand_norm == target_norm:
            return item

        shorter, longer = (target_norm, cand_norm) if len(target_norm) <= len(cand_norm) else (cand_norm, target_norm)
        if len(shorter) >= 4 and re.search(rf"\b{re.escape(shorter)}\b", longer):
            score = 0.90
        else:
            score = difflib.SequenceMatcher(None, target_norm, cand_norm).ratio()

        if score > best_score:
            best_score = score
            best_item = item

    return best_item if best_score >= 0.72 else None


def get_youtube_service(is_channel_b):
    client_id = os.environ.get("YT_CLIENT_ID") or os.environ.get("GMAIL_CLIENT_ID", "")
    client_secret = os.environ.get("YT_CLIENT_SECRET") or os.environ.get("GMAIL_CLIENT_SECRET", "")
    token_env = channels.env_name("YT_REFRESH_TOKEN", "channel_b") if is_channel_b else channels.env_name("YT_REFRESH_TOKEN", "channel_a")
    refresh_token = os.environ.get(token_env, "")

    if not all([client_id, client_secret, refresh_token]):
        print(f"[!] Credenziali YouTube mancanti ({token_env}). Salto aggiornamento descrizione.")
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


def prepend_spotify_link(description, spotify_url):
    desc = str(description or "")
    existing_urls = re.findall(r"https?://[^\s]+", desc)
    has_spotify_url = any(
        _is_spotify_url(url.rstrip(".,;)"))
        for url in existing_urls
    )
    if spotify_url in desc or has_spotify_url:
        return desc, False
    header = f"🎧 Listen on Spotify: {spotify_url}"
    new_desc = f"{header}\n\n{desc}".strip() if desc.strip() else header
    return new_desc[:5000], True


def update_video_description(youtube, video_id, spotify_url):
    resp = youtube.videos().list(part="snippet", id=video_id).execute()
    items = resp.get("items", [])
    if not items:
        return False, "video_not_found"

    snippet = items[0]["snippet"]
    new_desc, changed = prepend_spotify_link(snippet.get("description", ""), spotify_url)
    if not changed:
        return False, "already_present"

    update_snippet = {
        "title": snippet["title"],
        "description": new_desc,
        "categoryId": snippet.get("categoryId", "10"),
    }
    if snippet.get("tags"):
        update_snippet["tags"] = snippet["tags"]
    if snippet.get("defaultLanguage"):
        update_snippet["defaultLanguage"] = snippet["defaultLanguage"]
    if snippet.get("defaultAudioLanguage"):
        update_snippet["defaultAudioLanguage"] = snippet["defaultAudioLanguage"]

    youtube.videos().update(
        part="snippet",
        body={"id": video_id, "snippet": update_snippet},
    ).execute()
    return True, "updated"


def sync_releases_to_youtube(releases, history, send_telegram_fn=None):
    """Sincronizza i link Spotify delle nuove uscite DistroKid nelle descrizioni dei video YouTube in history.json."""
    history_changed = False
    yt_cache = {}

    for rel in releases or []:
        spotify_url = rel.get("spotify_url", "").strip()
        if not spotify_url:
            continue

        item = find_matching_history_item(rel, history)
        if not item:
            print(f"[YT Sync] Nessun video trovato in history.json per: {rel.get('title')}")
            continue

        if item.get("yt_spotify_synced") and item.get("spotify_url") == spotify_url:
            continue

        is_channel_b = channels.is_b(rel.get("artist", ""))
        if is_channel_b not in yt_cache:
            yt_cache[is_channel_b] = get_youtube_service(is_channel_b)
        youtube = yt_cache[is_channel_b]
        if not youtube:
            continue

        updated_ids = []
        skipped_ids = []
        errors = []

        for vid in item.get("youtube_video_ids", []):
            try:
                ok, status = update_video_description(youtube, vid, spotify_url)
                if ok:
                    updated_ids.append(vid)
                elif status == "already_present":
                    skipped_ids.append(vid)
            except Exception as e:
                errors.append(f"{vid}: {e}")
                print(f"[!] Errore aggiornamento YouTube {vid}: {e}")

        if (updated_ids or skipped_ids) and not errors:
            item["spotify_url"] = spotify_url
            item["yt_spotify_synced"] = True
            history_changed = True

        if updated_ids and send_telegram_fn:
            links_txt = "\n".join(f"• https://youtu.be/{v}" for v in updated_ids)
            msg = (
                f"🔗 <b>Descrizione YouTube aggiornata con Spotify!</b>\n"
                f"🎵 <b>Brano:</b> {html.escape(rel.get('title', ''))} ({html.escape(rel.get('artist', ''))})\n"
                f"🎧 <b>Spotify:</b> {html.escape(spotify_url)}\n"
                f"▶️ <b>Video aggiornati ({len(updated_ids)}):</b>\n{links_txt}"
            )
            send_telegram_fn(msg)

    return history_changed
