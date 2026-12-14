"""
Raccoglitore deterministico (0 token AI) di trend e meme delle ultime 7 giornate
su YouTube, TikTok, Spotify e Apple Music per Italia, Europa e USA.
Ottimizzato con fetch parallelo, deadline globale, cache su disco con TTL e pre-filtro anti-duplicati.
"""
from __future__ import annotations

import email.utils
import json
import os
import re
import time
import urllib.parse
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

DEFAULT_WINDOW_DAYS = 7
DEFAULT_CACHE_TTL_HOURS = 3.0
HTTP_TIMEOUT_S = 6
DEFAULT_TOTAL_TIMEOUT_S = 18.0
DEFAULT_MAX_WORKERS = 8
DEFAULT_CACHE_FILE = ".cache/trends_7d_cache.json"
USER_AGENT = "MusicCreation-TrendBot/1.1 (+https://github.com/imerioSp/MusicCreation)"

_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "del", "della", "delle",
    "degli", "con", "per", "una", "uno", "che", "non", "su", "in", "di", "da",
    "ai", "version", "multilingual", "phonk", "funk", "remix", "official", "audio",
    "video", "song", "trend", "viral", "tiktok", "youtube", "spotify", "music",
}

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


def _tokenize_title(text: str) -> set[str]:
    clean = re.sub(r"[^a-z0-9\s]", " ", str(text or "").lower())
    return {tok for tok in clean.split() if len(tok) >= 3 and tok not in _STOPWORDS}


def filter_novel_trend_items(
    items: list[dict[str, str]],
    exclude_titles: list[str] | None = None,
) -> list[dict[str, str]]:
    """Scarta deterministicamente gli item che corrispondono a titoli/temi gia' presenti in history.json."""
    if not items:
        return []
    if not exclude_titles:
        return list(items)

    hist_token_sets = [_tokenize_title(t) for t in exclude_titles if str(t or "").strip()]
    hist_token_sets = [s for s in hist_token_sets if s]
    hist_norms = [
        re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()
        for t in exclude_titles
        if len(str(t or "").strip()) >= 5
    ]

    kept: list[dict[str, str]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
        cand_tokens = _tokenize_title(title)

        is_dup = False
        for hn in hist_norms:
            if len(hn) >= 6 and (hn in norm_title or norm_title in hn):
                is_dup = True
                break
        if not is_dup and len(cand_tokens) >= 2:
            for hset in hist_token_sets:
                overlap = len(cand_tokens & hset)
                min_len = min(len(cand_tokens), len(hset))
                if min_len >= 2 and overlap >= 2 and (overlap / min_len) >= 0.75:
                    is_dup = True
                    break
        if not is_dup:
            kept.append(it)
    return kept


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
    except (ET.ParseError, DefusedXmlException):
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


def _fetch_one_apple_market(
    cc: str, region: str, label: str, limit: int, http_get
) -> list[dict[str, str]]:
    url = f"https://rss.marketingtools.apple.com/api/v2/{cc}/music/most-played/15/songs.json"
    try:
        r = http_get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S)
        if r.status_code == 200:
            return parse_apple_music_chart_json(
                r.json(), region=region, country_label=label, limit=limit
            )
    except Exception:
        pass
    return []


_GT_NS = {"ht": "https://trends.google.com/trending/rss"}


def _parse_gtrends_traffic(raw_traffic: str) -> int:
    """Converte stringhe Google Trends (es. '200K+', '50,000+', '2M+') in intero comparabile."""
    s = str(raw_traffic or "").strip().upper().replace(",", "").replace("+", "").replace(" ", "")
    if not s:
        return 0
    mult = 1
    if s.endswith("M"):
        mult = 1_000_000
        s = s[:-1]
    elif s.endswith("K"):
        mult = 1_000
        s = s[:-1]
    try:
        return int(float(s) * mult)
    except ValueError:
        return 0


def parse_google_trends_rising_7d(
    xml_text: str,
    *,
    region: str,
    country_label: str,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    min_traffic: int = 1000,
    limit: int = 8,
) -> list[dict[str, str]]:
    """Estrae da Google Trends RSS solo i trend in crescita degli ultimi N giorni ordinati per slancio."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except (ET.ParseError, DefusedXmlException):
        return []

    scored: list[tuple[int, dict[str, str]]] = []
    seen: set[str] = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        if not title:
            continue
        if pub_raw and not is_within_last_n_days(pub_raw, now_utc=now_utc, days=days):
            continue
        traffic_raw = (item.findtext("ht:approx_traffic", namespaces=_GT_NS) or "").strip()
        traffic_val = _parse_gtrends_traffic(traffic_raw)
        if traffic_raw and traffic_val < min_traffic:
            continue
        norm_k = title.lower()
        if norm_k in seen:
            continue
        seen.add(norm_k)
        dt = parse_rss_pubdate(pub_raw)
        label_traffic = f"📈 {traffic_raw}" if traffic_raw else "📈 Rising"
        scored.append(
            (
                traffic_val,
                {
                    "platform": "Google Trends (Rising 7d)",
                    "region": region,
                    "country": country_label,
                    "title": f"{title[:100]} ({label_traffic})",
                    "date": dt.strftime("%Y-%m-%d") if dt else "",
                    "trend_status": "rising",
                    "traffic": traffic_raw or "rising",
                },
            )
        )

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in scored[:limit]]


def _fetch_one_google_trend(
    geo: str, region: str, now_utc: datetime | None, days: int, limit: int, http_get
) -> list[dict[str, str]]:
    hours = max(24, min(168, int(days) * 24))
    urls = (
        f"https://trends.google.com/trending/rss?geo={geo}&hours={hours}",
        f"https://trends.google.com/trending/rss?geo={geo}",
    )
    for url in urls:
        try:
            r = http_get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S)
            if r.status_code == 200 and r.text:
                parsed = parse_google_trends_rising_7d(
                    r.text,
                    region=region,
                    country_label=geo,
                    now_utc=now_utc,
                    days=days,
                    limit=limit,
                )
                if parsed:
                    return parsed
        except Exception:
            continue
    return []


def _fetch_one_platform_news(
    platform: str,
    region: str,
    hl: str,
    gl: str,
    query: str,
    now_utc: datetime | None,
    days: int,
    limit: int,
    http_get,
) -> list[dict[str, str]]:
    q_enc = urllib.parse.quote(f"{query} when:{max(1, int(days))}d")
    ceid = f"{gl}:{hl.split('-')[0]}"
    url = f"https://news.google.com/rss/search?q={q_enc}&hl={hl}&gl={gl}&ceid={ceid}"
    try:
        r = http_get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT_S)
        if r.status_code == 200:
            return parse_rss_items_last_n_days(
                r.text,
                platform=platform,
                region=region,
                country_label=gl,
                now_utc=now_utc,
                days=days,
                limit=limit,
            )
    except Exception:
        pass
    return []


def fetch_apple_music_charts(
    *,
    limit_per_market: int = 6,
    http_get=requests.get,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for cc, region, label in APPLE_MUSIC_MARKETS:
        items.extend(_fetch_one_apple_market(cc, region, label, limit_per_market, http_get))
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
        items.extend(_fetch_one_google_trend(geo, region, now_utc, days, limit_per_geo, http_get))
    return items


def fetch_platform_news_7d(
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    limit_per_query: int = 4,
    http_get=requests.get,
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for platform, region, hl, gl, query in PLATFORM_NEWS_QUERIES:
        items.extend(
            _fetch_one_platform_news(
                platform, region, hl, gl, query, now_utc, days, limit_per_query, http_get
            )
        )
    return items


def _load_valid_cache(
    cache_file: Path,
    *,
    days: int,
    start_str: str,
    end_str: str,
    ttl_hours: float,
    now_ts: float,
) -> dict[str, Any] | None:
    if ttl_hours <= 0 or not cache_file.is_file():
        return None
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if not isinstance(cached, dict):
            return None
        fetched_at = float(cached.get("fetched_at_ts") or 0.0)
        if (now_ts - fetched_at) > (ttl_hours * 3600.0):
            return None
        if int(cached.get("window_days") or 0) != int(days):
            return None
        if cached.get("start_date") != start_str or cached.get("end_date") != end_str:
            return None
        items = cached.get("items")
        if isinstance(items, list):
            return {
                "window_days": days,
                "start_date": start_str,
                "end_date": end_str,
                "items": items,
                "cached": True,
            }
    except Exception:
        return None
    return None


def _save_cache(cache_file: Path, bundle: dict[str, Any], now_ts: float) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "fetched_at_ts": round(now_ts, 2),
            "window_days": bundle["window_days"],
            "start_date": bundle["start_date"],
            "end_date": bundle["end_date"],
            "items": bundle["items"],
        }
        tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cache_file)
    except OSError:
        pass


def collect_7day_trends(
    *,
    now_utc: datetime | None = None,
    days: int = DEFAULT_WINDOW_DAYS,
    cache_path: str | Path | None = None,
    ttl_hours: float | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
    total_timeout_s: float = DEFAULT_TOTAL_TIMEOUT_S,
    http_get=requests.get,
) -> dict[str, Any]:
    """
    Raccoglie in parallelo tutti i segnali degli ultimi N giorni con cache su disco TTL.
    In TESTING=1 non esegue chiamate HTTP a meno che TREND_SOURCES_ALLOW_HTTP=1 o http_get custom.
    """
    _, _, start_str, end_str = get_7day_window(now_utc=now_utc, days=days)
    is_testing = os.environ.get("TESTING") == "1"
    allow_http = os.environ.get("TREND_SOURCES_ALLOW_HTTP") == "1" or (http_get is not requests.get)

    if is_testing and not allow_http and cache_path is None:
        return {
            "window_days": days,
            "start_date": start_str,
            "end_date": end_str,
            "items": [],
            "cached": False,
        }

    eff_ttl = (
        float(ttl_hours)
        if ttl_hours is not None
        else float(os.environ.get("TREND_CACHE_TTL_HOURS", str(DEFAULT_CACHE_TTL_HOURS)) or DEFAULT_CACHE_TTL_HOURS)
    )
    eff_cache = (
        Path(cache_path)
        if cache_path is not None
        else (None if is_testing else Path(os.environ.get("TREND_CACHE_FILE", DEFAULT_CACHE_FILE)))
    )
    now_ts = time.time()

    if eff_cache is not None:
        hit = _load_valid_cache(
            eff_cache,
            days=days,
            start_str=start_str,
            end_str=end_str,
            ttl_hours=eff_ttl,
            now_ts=now_ts,
        )
        if hit is not None:
            return hit

    if is_testing and not allow_http:
        return {
            "window_days": days,
            "start_date": start_str,
            "end_date": end_str,
            "items": [],
            "cached": False,
        }

    tasks: list[tuple[Any, tuple[Any, ...]]] = []
    for cc, region, label in APPLE_MUSIC_MARKETS:
        tasks.append((_fetch_one_apple_market, (cc, region, label, 6, http_get)))
    for geo, region in GOOGLE_TRENDS_GEOS:
        tasks.append((_fetch_one_google_trend, (geo, region, now_utc, days, 6, http_get)))
    for platform, region, hl, gl, query in PLATFORM_NEWS_QUERIES:
        tasks.append((_fetch_one_platform_news, (platform, region, hl, gl, query, now_utc, days, 4, http_get)))

    items: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)))
    try:
        futures = [executor.submit(fn, *args) for fn, args in tasks]
        try:
            for fut in as_completed(futures, timeout=max(0.5, float(total_timeout_s))):
                try:
                    chunk = fut.result(timeout=0.1)
                except Exception:
                    continue
                for it in chunk:
                    dedup_k = (
                        str(it.get("region", "")),
                        str(it.get("platform", "")),
                        str(it.get("title", "")).lower(),
                    )
                    if dedup_k not in seen_keys:
                        seen_keys.add(dedup_k)
                        items.append(it)
        except TimeoutError:
            pass
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    bundle = {
        "window_days": days,
        "start_date": start_str,
        "end_date": end_str,
        "items": items,
        "cached": False,
    }
    if eff_cache is not None and items:
        _save_cache(eff_cache, bundle, now_ts)
    return bundle


def format_trends_dossier(
    bundle: dict[str, Any],
    max_per_group: int = 8,
    exclude_titles: list[str] | None = None,
) -> str:
    """Formatta il dossier dei trend raccolti in modo compatto per il prompt AI."""
    start_str = str(bundle.get("start_date") or "")
    end_str = str(bundle.get("end_date") or "")
    raw_items = bundle.get("items") or []
    items = filter_novel_trend_items(raw_items, exclude_titles=exclude_titles) if exclude_titles else raw_items

    lines = [
        f"FINESTRA TEMPORALE RIGIDA (ULTIMI {bundle.get('window_days', DEFAULT_WINDOW_DAYS)} GIORNI): "
        f"dal {start_str} al {end_str} (UTC).",
        "PIATTAFORME TARGET: YouTube, TikTok, Spotify, Apple Music.",
        "AREE GEOGRAFICHE TARGET: Italia, Europa (DE, FR, ES, UK, CZ, PL), USA.",
        "REGOLA GOOGLE TRENDS (ULTIMI 7 GIORNI — SOLO IN CRESCITA / RISING): sfrutta prioritariamente Google Trends filtrato sugli ultimi 7 giorni (now 7-d / hours=168) selezionando ESCLUSIVAMENTE trend e meme IN CRESCITA (Rising / Breakout). Proponi SOLO trend, meme, suoni TikTok o hit musicali "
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
        for platform in ("Google Trends (Rising 7d)", "Google Trends", "Apple Music", "TikTok", "Spotify", "YouTube"):
            entries = grouped.get((region, platform))
            if entries:
                lines.append(f"- {region} | {platform}: " + " ; ".join(entries))

    return "\n".join(lines)
