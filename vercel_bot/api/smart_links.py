"""Mini Smart-Link Hub pubblico (/go e /go/<slug>) servito dallo stesso Flask deploy Vercel."""
from __future__ import annotations

from api import channels
import html
import re
import time
import urllib.parse
from typing import Any

_CACHE_TTL_SEC = 120.0
_CATALOG_CACHE: dict[str, Any] = {"ts": 0.0, "tracks": []}

_ALLOWED_REDIRECT_HOSTS = {
    "open.spotify.com",
    "youtu.be",
    "youtube.com",
    "www.youtube.com",
    "music.youtube.com",
}


def clear_smart_links_cache() -> None:
    _CATALOG_CACHE["ts"] = 0.0
    _CATALOG_CACHE["tracks"] = []


def make_slug(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9\s_-]", "", str(text or "").strip())
    return re.sub(r"[\s-]+", "_", clean).strip("_").lower()[:64]


def is_safe_public_music_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
        return parsed.scheme == "https" and (parsed.hostname or "").lower() in _ALLOWED_REDIRECT_HOSTS
    except ValueError:
        return False


def build_public_catalog(history_items: list[Any] | None) -> list[dict[str, str]]:
    """Estrae SOLO campi pubblici sicuri (mai drive_url, prompt o lyrics) dai brani rilasciati."""
    tracks: list[dict[str, str]] = []
    seen_slugs: set[str] = set()

    for item in reversed(history_items or []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue

        spotify_url = str(item.get("spotify_url") or "").strip()
        if not is_safe_public_music_url(spotify_url):
            spotify_url = ""

        yt_url = str(item.get("youtube_url") or "").strip()
        if not is_safe_public_music_url(yt_url):
            vids = item.get("youtube_video_ids") or []
            if isinstance(vids, list) and vids and str(vids[0]).strip():
                cand = f"https://youtu.be/{str(vids[0]).strip()}"
                yt_url = cand if is_safe_public_music_url(cand) else ""
            else:
                yt_url = ""

        if not spotify_url and not yt_url:
            continue

        slug = make_slug(item.get("slug") or title)
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)

        ch_raw = str(item.get("channel") or item.get("artist") or channels.A()).strip()
        artist = channels.B() if channels.is_b(ch_raw) else channels.A()
        tracks.append({
            "slug": slug,
            "title": title[:90],
            "artist": artist,
            "genre": str(item.get("genre") or "").strip()[:48],
            "spotify_url": spotify_url,
            "youtube_url": yt_url,
        })

    return tracks


def get_cached_public_catalog(fetch_history_fn, *, force_refresh: bool = False) -> list[dict[str, str]]:
    now = time.monotonic()
    if not force_refresh and _CATALOG_CACHE["tracks"] and (now - float(_CATALOG_CACHE["ts"])) < _CACHE_TTL_SEC:
        return list(_CATALOG_CACHE["tracks"])
    try:
        raw = fetch_history_fn()
        tracks = build_public_catalog(raw if isinstance(raw, list) else [])
    except Exception:
        return list(_CATALOG_CACHE["tracks"])
    _CATALOG_CACHE["ts"] = now
    _CATALOG_CACHE["tracks"] = tracks
    return list(tracks)


def find_track_by_slug(tracks: list[dict[str, str]], slug: str) -> dict[str, str] | None:
    target = make_slug(slug)
    if not target:
        return None
    for t in tracks:
        if t["slug"] == target:
            return t
    for t in tracks:
        if target in t["slug"] or t["slug"] in target:
            return t
    return None


def _page_shell(title: str, body_html: str) -> str:
    safe_t = html.escape(title)
    return (
        "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{safe_t}</title>"
        "<style>"
        "body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
        "background:#0b0d14;color:#f4f6fb;display:flex;justify-content:center;padding:24px 16px;}"
        ".wrap{width:100%;max-width:460px;}"
        ".card{background:#151926;border:1px solid #262c40;border-radius:16px;padding:18px;margin-bottom:14px;}"
        "h1{font-size:1.35rem;margin:0 0 6px;} .sub{color:#9aa4bf;font-size:.9rem;margin:0 0 14px;}"
        ".btn{display:block;text-align:center;text-decoration:none;font-weight:700;padding:13px 16px;"
        "border-radius:12px;margin-top:10px;color:#fff;}"
        ".sp{background:#1db954;} .yt{background:#e52d27;} .ghost{background:#23293d;font-weight:600;}"
        ".meta{font-size:.8rem;color:#8a94b0;margin-top:4px;}"
        "</style></head><body><main class='wrap'>"
        f"{body_html}</main></body></html>"
    )


def render_track_page(track: dict[str, str]) -> str:
    btns = []
    if track.get("spotify_url"):
        btns.append(f"<a class='btn sp' href='/go/{html.escape(track['slug'], quote=True)}?to=spotify'>🎧 Ascolta su Spotify</a>")
    if track.get("youtube_url"):
        btns.append(f"<a class='btn yt' href='/go/{html.escape(track['slug'], quote=True)}?to=youtube'>▶️ Guarda su YouTube</a>")
    btns.append("<a class='btn ghost' href='/go'>🎵 Tutti i brani</a>")

    genre_part = f" • {html.escape(track['genre'])}" if track.get("genre") else ""
    body = (
        "<section class='card'>"
        f"<h1>{html.escape(track['title'])}</h1>"
        f"<p class='sub'>{html.escape(track['artist'])}{genre_part}</p>"
        + "".join(btns)
        + "</section>"
    )
    return _page_shell(f"{track['title']} — {track['artist']}", body)


def render_catalog_page(tracks: list[dict[str, str]]) -> str:
    cards = []
    for t in tracks[:20]:
        links = []
        if t.get("spotify_url"):
            links.append(f"<a class='btn sp' href='/go/{html.escape(t['slug'], quote=True)}?to=spotify'>🎧 Spotify</a>")
        if t.get("youtube_url"):
            links.append(f"<a class='btn yt' href='/go/{html.escape(t['slug'], quote=True)}?to=youtube'>▶️ YouTube</a>")
        cards.append(
            "<article class='card'>"
            f"<div><strong>{html.escape(t['title'])}</strong></div>"
            f"<div class='meta'>{html.escape(t['artist'])}</div>"
            + "".join(links)
            + "</article>"
        )
    if not cards:
        cards.append("<section class='card'><p class='sub'>Catalogo in aggiornamento.</p></section>")
    body = f"<h1>🎧 {html.escape(channels.B())} &amp; {html.escape(channels.A())}</h1><p class='sub'>Ascolta le ultime uscite ufficiali</p>" + "".join(cards)
    return _page_shell(f"{channels.B()} & {channels.A()} — Smart Links", body)
