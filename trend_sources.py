"""
Raccoglitore deterministico (0 token AI) di trend e meme delle ultime 7 giornate
su YouTube, TikTok, Spotify e Apple Music per Italia, Europa e USA.
Usa solo stdlib + requests (nessuna dipendenza extra).
"""
from __future__ import annotations

import email.utils
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

DEFAULT_WINDOW_DAYS = 7
HTTP_TIMEOUT_S = 8
USER_AGENT = "MusicCreation-TrendBot/1.0 (+https://github.com/imerioSp/MusicCreation)"

APPLE_MUSIC_MARKETS: tuple[tuple[str, str, str], ...] = (
    ("it", "Italia", "IT"),
    ("de", "Europa", "DE"),
    ("fr", "Europa", "FR"),
    ("es", "Europa", "ES"),
    ("gb", "Europa", "UK"),
    ("cz", "Europa", "CZ"),
    ("us", "USA", "US"),
)

GOOGLE_TRENDS_GEOS: tuple[tuple[str, str], ...] = (
    ("IT", "Italia"),
    ("GB", "Europa"),
    ("DE", "Europa"),
    ("FR", "Europa"),
    ("ES", "Europa"),
    ("US", "USA"),
)

PLATFORM_NEWS_QUERIES: tuple[tuple[str, str, str, str, str], ...] = (
    # (piattaforma, area, hl, gl, query)
    ("TikTok", "Italia", "it", "IT", "TikTok trend meme canzone virale Italia"),
    ("TikTok", "Europa", "en-GB", "GB", "TikTok viral sound meme song trend Europe"),
    ("TikTok", "USA", "en-US", "US", "TikTok viral song meme trend US"),
    ("Spotify", "Italia", "it", "IT", "Spotify Viral 50 Italia classifica canzoni"),
    ("Spotify", "Europa", "en-GB", "GB", "Spotify Viral 50 Europe trending song"),
    ("Spotify", "USA", "en-US", "US", "Spotify Viral 50 USA trending song"),
    ("YouTube", "Italia", "it", "IT", "YouTube tendenze musica meme virale Italia"),
    ("YouTube", "USA", "en-US", "US", "YouTube trending music video meme viral"),
    ("Apple Music", "USA", "en-US", "US", "Apple Music top chart viral song"),
)


def resolve_window_days(days: int | str | None = None) -> int:
    """Normalizza la finestra temporale a un intero >= 1, con fallback sicuro."""
    try:
        return max(1, int(days if days is not None else DEFAULT_WINDOW_DAYS))
    except (TypeError, ValueError):
        return DEFAULT_WINDOW_DAYS


def get_7day_window(
    now_utc: datetime | None = None, days: int = DEFAULT_WINDOW_DAYS
) -> tuple[datetime, datetime, str, str]:
    """Restituisce (start_dt, end_dt, start_iso_date, end_iso_date) per la finestra di N giorni."""
    end_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_dt = end_dt - timedelta(days=resolve_window_days(days))
    return start_dt, end_dt, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")


def parse_rss_pubdate(raw_date: str) -> datetime | None:
    s = str(raw_date or "").strip()
    if not s:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_within_last_n_days(
    raw_date: str,
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
) -> bool:
    """Restituisce True solo se la data ricade nella finestra [now - days, now + 6h]."""
    dt = parse_rss_pubdate(raw_date)
    if dt is None:
        return False
    end_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_dt = end_dt - timedelta(days=resolve_window_days(days))
    return start_dt <= dt <= (end_dt + timedelta(hours=6))


def parse_apple_music_chart_json(
    payload: dict[str, Any],
    *,
    region: str,
    country_label: str,
    limit: int = 8,
) -> list[dict[str, str]]:
    feed = payload.get("feed") if isinstance(payload, dict) else None
    results = feed.get("results") if isinstance(feed, dict) else None
    if not isinstance(results, list):
        return []
    out: list[dict[str, str]] = []
    for item in results[:limit]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        artist = str(item.get("artistName") or "").strip()
        if not name:
            continue
        out.append(
            {
                "platform": "Apple Music",
                "region": region,
                "country": country_label,
                "title": f"{name} — {artist}" if artist else name,
                "date": str(item.get("releaseDate") or ""),
            }
        )
    return out


def parse_rss_items_last_n_days(
    xml_text: str,
    *,
    platform: str,
    region: str,
    country_label: str,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    limit: int = 8,
) -> list[dict[str, str]]:
    """Estrae solo gli item RSS/Google Trends/Google News pubblicati negli ultimi N giorni."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        if not title:
            continue
        if pub_raw and not is_within_last_n_days(pub_raw, now_utc=now_utc, days=days):
            continue
        # Pulisce suffisso testata di Google News ("Titolo - Testata")
        clean_title = re.sub(r"\s+-\s+[^-]{2,45}$", "", title).strip() or title
        norm_k = clean_title.lower()
        if norm_k in seen:
            continue
        seen.add(norm_k)
        dt = parse_rss_pubdate(pub_raw)
        out.append(
            {
                "platform": platform,
                "region": region,
                "country": country_label,
                "title": clean_title[:120],
                "date": dt.strftime("%Y-%m-%d") if dt else "",
            }
        )
        if len(out) >= limit:
            break
    return out


def _safe_get(url: str, http_get, *, label: str):
    """GET con timeout e diagnostica compatta; restituisce None se non utilizzabile."""
    try:
        resp = http_get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S)
    except Exception as exc:
        print(f"[!] Trend source non raggiungibile ({label}): {exc}")
        return None
    if resp.status_code != 200:
        print(f"[!] Trend source HTTP {resp.status_code} ({label})")
        return None
    return resp


def fetch_apple_music_charts(
    *,
    limit_per_market: int = 6,
    http_get=requests.get,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for cc, region, label in APPLE_MUSIC_MARKETS:
        url = f"https://rss.marketingtools.apple.com/api/v2/{cc}/music/most-played/15/songs.json"
        resp = _safe_get(url, http_get, label=f"Apple Music {label}")
        if resp is None:
            continue
        try:
            payload = resp.json()
        except Exception as exc:
            print(f"[!] Apple Music JSON non valido ({label}): {exc}")
            continue
        items.extend(
            parse_apple_music_chart_json(
                payload,
                region=region,
                country_label=label,
                limit=limit_per_market,
            )
        )
    return items


def fetch_google_trends_7d(
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    limit_per_geo: int = 6,
    http_get=requests.get,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for geo, region in GOOGLE_TRENDS_GEOS:
        url = f"https://trends.google.com/trending/rss?geo={geo}"
        resp = _safe_get(url, http_get, label=f"Google Trends {geo}")
        if resp is None:
            continue
        items.extend(
            parse_rss_items_last_n_days(
                resp.text,
                platform="Google Trends",
                region=region,
                country_label=geo,
                now_utc=now_utc,
                days=days,
                limit=limit_per_geo,
            )
        )
    return items


def fetch_platform_news_7d(
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    limit_per_query: int = 4,
    http_get=requests.get,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    win_days = resolve_window_days(days)
    for platform, region, hl, gl, query in PLATFORM_NEWS_QUERIES:
        q_enc = urllib.parse.quote(f"{query} when:{win_days}d")
        ceid = f"{gl}:{hl.split('-')[0]}"
        url = f"https://news.google.com/rss/search?q={q_enc}&hl={hl}&gl={gl}&ceid={ceid}"
        resp = _safe_get(url, http_get, label=f"{platform} news {gl}")
        if resp is None:
            continue
        items.extend(
            parse_rss_items_last_n_days(
                resp.text,
                platform=platform,
                region=region,
                country_label=gl,
                now_utc=now_utc,
                days=win_days,
                limit=limit_per_query,
            )
        )
    return items


def collect_7day_trends(
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, Any]:
    """Raccoglie tutti i segnali degli ultimi N giorni (disattivato in TESTING=1)."""
    win_days = resolve_window_days(days)
    _, _, start_str, end_str = get_7day_window(now_utc=now_utc, days=win_days)
    if os.environ.get("TESTING") == "1" and os.environ.get("TREND_SOURCES_ALLOW_HTTP") != "1":
        return {
            "window_days": win_days,
            "start_date": start_str,
            "end_date": end_str,
            "items": [],
        }

    items: list[dict[str, str]] = []
    items.extend(fetch_apple_music_charts())
    items.extend(fetch_google_trends_7d(now_utc=now_utc, days=win_days))
    items.extend(fetch_platform_news_7d(now_utc=now_utc, days=win_days))
    return {
        "window_days": win_days,
        "start_date": start_str,
        "end_date": end_str,
        "items": items,
    }


def format_trends_dossier(bundle: dict[str, Any], max_per_group: int = 8) -> str:
    """Formatta il dossier dei trend raccolti in modo compatto per il prompt AI."""
    start_str = str(bundle.get("start_date") or "")
    end_str = str(bundle.get("end_date") or "")
    items = bundle.get("items") or []

    lines = [
        f"FINESTRA TEMPORALE RIGIDA (ULTIMI {bundle.get('window_days', DEFAULT_WINDOW_DAYS)} GIORNI): "
        f"dal {start_str} al {end_str} (UTC).",
        "PIATTAFORME TARGET: YouTube, TikTok, Spotify, Apple Music.",
        "AREE GEOGRAFICHE TARGET: Italia, Europa (DE, FR, ES, UK, CZ, PL), USA.",
        "REGOLA DI FRESCHEZZA OBBLIGATORIA: proponi SOLO trend, meme, suoni TikTok o hit musicali "
        f"emersi o con picco di ricerca documentato tra il {start_str} e il {end_str}. "
        "SCARTA meme o canzoni vecchie di settimane/mesi se non hanno avuto un nuovo picco negli ultimi 7 giorni.",
    ]

    if not items:
        lines.append(
            "Usa Google Search con filtri temporali espliciti sugli ultimi 7 giorni "
            "(es. ultimi 7 giorni / this week) su YouTube Charts, TikTok Creative Center, "
            "Spotify Viral 50 e Apple Music Charts per Italia, Europa e USA."
        )
        return "\n".join(lines)

    lines.append("\nSEGNALI LIVE VERIFICATI NEGLI ULTIMI 7 GIORNI:")
    grouped: dict[tuple[str, str], list[str]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        key = (str(it.get("region") or "Global"), str(it.get("platform") or "Web"))
        bucket = grouped.setdefault(key, [])
        if len(bucket) >= max_per_group:
            continue
        c_lbl = str(it.get("country") or "").strip()
        d_lbl = str(it.get("date") or "").strip()
        meta = f" [{c_lbl}{(', ' + d_lbl) if d_lbl else ''}]" if (c_lbl or d_lbl) else ""
        bucket.append(f"{it.get('title', '')}{meta}")

    for region in ("Italia", "Europa", "USA"):
        for platform in ("Apple Music", "TikTok", "Spotify", "YouTube", "Google Trends"):
            entries = grouped.get((region, platform))
            if entries:
                lines.append(f"- {region} | {platform}: " + " ; ".join(entries))

    return "\n".join(lines)
