"""Conteggio e catalogo dei comandi Telegram."""

from api.webhook_transport import guarded_call
from api.webhook_constants import contents_url
import base64
import html
import json
import os
import time
from datetime import datetime, timezone
import requests
from requests.adapters import HTTPAdapter
from api import kv_store

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=8, pool_maxsize=8)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)


def _http_get(url, **kwargs):
    if str(getattr(requests.get, "__module__", "")).startswith("unittest.mock") or hasattr(requests.get, "assert_called"):
        return requests.get(url, **kwargs)
    return guarded_call(_HTTP_SESSION.get, url, kwargs)


def _http_put(url, **kwargs):
    if str(getattr(requests.put, "__module__", "")).startswith("unittest.mock") or hasattr(requests.put, "assert_called"):
        return requests.put(url, **kwargs)
    return guarded_call(_HTTP_SESSION.put, url, kwargs)


USAGE_FILE = "bot_command_usage.json"
_CACHE_TTL_SEC = 15.0
_USAGE_CACHE: dict[str, object] = {"ts": 0.0, "data": None}

# Catalogo completo e ordinato di tutti i comandi del bot
COMMAND_CATALOG = [
    # Operazioni & Coda
    {"cmd": "pending", "cat": "ops", "short": "📥 Coda OK/KO", "desc": "Elementi in attesa con pulsanti OK/KO", "menu_desc": "📥 Elementi in attesa (OK/KO)", "quick": True},
    {"cmd": "digest", "cat": "ops", "short": "📬 Digest Gmail", "desc": "Controllo 4 caselle Gmail + segna letti", "menu_desc": "📬 Controllo 4 caselle Gmail", "quick": True},
    {"cmd": "review", "cat": "ops", "short": "🛠️ Code Review", "desc": "OpenCode code review (/review, /review all, /review status)", "menu_desc": "🛠️ OpenCode code review (o /review all)", "quick": True},
    {"cmd": "status", "cat": "ops", "short": "⚙️ Stato Actions", "desc": "Ultime esecuzioni GitHub Actions", "menu_desc": "⚙️ Ultime esecuzioni GitHub Actions", "quick": True},
    {"cmd": "checktokens", "cat": "ops", "short": "🔌 Check Token", "desc": "Verifica live collegamenti YouTube (2) e Gmail (4) dopo /refreshtoken", "menu_desc": "🔌 Verifica collegamenti YouTube e Gmail", "quick": True},
    # YouTube & Social
    {"cmd": "ytcheck", "cat": "yt", "short": "🚨 Check 48h/7g", "desc": "Check Express lanci YT (48h / 7gg / 30gg)", "menu_desc": "🚨 Check Express lanci YT (48h/7g/30g)", "quick": True},
    {"cmd": "ytcomment", "cat": "yt", "short": "💬 YT Commenti", "desc": "Controlla nuovi commenti YT/IG/TikTok e genera risposte SMM", "menu_desc": "💬 Controlla commenti YT/IG/TikTok", "quick": True},
    {"cmd": "ytaudit", "cat": "yt", "short": "🎬 YT Audit", "desc": "Audit SEO catalogo YT (+ privati 24h); /ytaudit full = conformità su tutto il catalogo", "menu_desc": "🎬 Audit SEO o conformità YouTube", "quick": True},
    {"cmd": "ytplaylists", "cat": "yt", "short": "📂 YT Playlist", "desc": "Audit e riordino playlist YouTube", "menu_desc": "📂 Audit e riordino playlist YT", "quick": True},
    {"cmd": "ytstats", "cat": "yt", "short": "📊 YT Stats", "desc": "Metriche apprendimento YouTube Audit", "menu_desc": "📊 Metriche YouTube Audit", "quick": True},
    {"cmd": "scheduled", "cat": "yt", "short": "📅 Programmati", "desc": "Post programmati IG/TikTok/YT con riprogrammazione 1-tap", "menu_desc": "📅 Post programmati IG/TikTok/YT", "quick": True},
    {"cmd": "socialaudit", "cat": "yt", "short": "📱 Social Audit", "desc": "Audit SEO Instagram & TikTok (Buffer)", "menu_desc": "📱 Audit SEO Instagram & TikTok", "quick": True},
    # Musica & Produzione
    {"cmd": "ideas", "cat": "music", "short": "💡 Nuove Idee", "desc": "Ricerca nuove idee virali", "menu_desc": "💡 Ricerca nuove idee virali", "quick": True},
    {"cmd": "genera", "cat": "music", "short": "⚡ Genera", "desc": "Genera brano al volo (canale | genere | prompt)", "menu_desc": "⚡ Genera brano al volo", "quick": False},
    {"cmd": "tracks", "cat": "music", "short": "🎵 Brani", "desc": "Ultimi brani generati con stats e voto", "menu_desc": "🎵 Ultimi brani generati", "quick": True},
    # Finanza, AI & Prompt
    {"cmd": "costi", "cat": "ai", "short": "🤖 Costi AI", "desc": "Consumi token e costi AI (7gg / 30gg, alias /ai)", "menu_desc": "🤖 Consumi token e costi AI", "quick": True},
    {"cmd": "spese", "cat": "ai", "short": "💶 Spese", "desc": "Scadenzario abbonamenti attivi e rinnovi", "menu_desc": "💶 Scadenzario abbonamenti attivi", "quick": True},
    {"cmd": "curators", "cat": "ai", "short": "🎧 Curatori", "desc": "Stato CRM curatori Spotify e risposte", "menu_desc": "🎧 CRM curatori Spotify", "quick": True},
    {"cmd": "prompts", "cat": "ai", "short": "🧠 Prompts", "desc": "Versioni e regole dei 4 auto-optimizer", "menu_desc": "🧠 Stato 4 auto-optimizer prompt", "quick": True},
    {"cmd": "optimize", "cat": "ai", "short": "🛠️ Optimize", "desc": "Avvia auto-ottimizzazione prompt", "menu_desc": "🛠️ Lancia auto-ottimizzazione prompt", "quick": True},
    {"cmd": "pulse", "cat": "ai", "short": "📡 Pulse", "desc": "Report settimanale unificato", "menu_desc": "📡 Report settimanale unificato", "quick": True},
    # Menu & Utilita
    {"cmd": "menu", "cat": "util", "short": "📋 Menu", "desc": "Dashboard comandi ordinata per utilizzo", "menu_desc": "📋 Dashboard comandi (più usati in cima)", "quick": False},
    {"cmd": "syncmenu", "cat": "util", "short": "🔄 Sync Menu", "desc": "Aggiorna il menu nativo / di Telegram", "menu_desc": "🔄 Aggiorna menu comandi Telegram", "quick": False},
    {"cmd": "help", "cat": "util", "short": "❓ Help", "desc": "Mostra guida completa comandi", "menu_desc": "❓ Mostra guida completa comandi", "quick": False},
    {'cmd': 'drivesocial', 'cat': 'yt', 'short': '📁 Drive Social', 'desc': 'Scansiona Drive e propone/pubblica video su TikTok, Instagram Reels e YT Short', 'menu_desc': 'Verifica file Drive e pubblica su TT/IG/YT Short', 'quick': True},
    {'cmd': 'ytschedule', 'cat': 'yt', 'short': '📅 YT Privati ≥24h', 'desc': 'Verifica video privati su YouTube e forza schedulazione >=24h (/ytschedule force)', 'menu_desc': 'Schedula video privati YouTube (>=24h, anche force)', 'quick': True},
]

CATALOG_BY_CMD = {item["cmd"]: item for item in COMMAND_CATALOG}
COMMAND_ALIASES = {"programmati": "scheduled", "ai": "costi", "start": "menu", "opencode": "review", "ytcomments": "ytcomment", "commenti": "ytcomment", "testtokens": "checktokens", "verifytokens": "checktokens", "tokencheck": "checktokens"}
META_COMMANDS = {"menu", "help", "start", "syncmenu"}

CATEGORY_HEADERS = [
    ("ops", "📥 <b>Operazioni &amp; Coda</b>"),
    ("yt", "🎬 <b>YouTube &amp; Social</b>"),
    ("music", "🎵 <b>Musica &amp; Produzione</b>"),
    ("ai", "🤖 <b>AI, Finanza &amp; Prompt</b>"),
    ("util", "⚙️ <b>Menu &amp; Utilità</b>"),
]


def clear_usage_cache():
    _USAGE_CACHE["ts"] = 0.0
    _USAGE_CACHE["data"] = None


def normalize_command(raw_cmd: str) -> str:
    tok = str(raw_cmd or "").strip().split()[0] if str(raw_cmd or "").strip() else ""
    tok = tok.split("@")[0].lstrip("/").lower()
    return COMMAND_ALIASES.get(tok, tok)


def _remote_tracking_enabled(gh_headers: dict | None) -> bool:
    if os.environ.get("BOT_USAGE_TRACKING", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    auth = str((gh_headers or {}).get("Authorization") or "")
    tok = auth.replace("Bearer", "").strip()
    if not tok or tok.lower() in ("ghp_test", "test", "dummy", "fake"):
        return False
    return True


def _empty_usage() -> dict:
    return {"counts": {}, "last_used": {}, "updated_at": ""}


def _sanitize_usage(data) -> dict:
    if not isinstance(data, dict):
        return _empty_usage()
    raw_counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
    counts = {}
    for k, v in raw_counts.items():
        nk = normalize_command(k)
        if nk in CATALOG_BY_CMD and isinstance(v, (int, float)) and int(v) > 0:
            counts[nk] = counts.get(nk, 0) + int(v)
    last_used = data.get("last_used") if isinstance(data.get("last_used"), dict) else {}
    return {
        "counts": counts,
        "last_used": {normalize_command(k): str(v) for k, v in last_used.items() if normalize_command(k) in CATALOG_BY_CMD},
        "updated_at": str(data.get("updated_at") or ""),
    }


def _read_usage_with_sha(owner: str, repo: str, gh_headers: dict) -> tuple[dict, str | None]:
    url = contents_url(USAGE_FILE, owner, repo)
    r = _http_get(url, headers=gh_headers, timeout=4)
    if r.status_code == 404:
        return _empty_usage(), None
    r.raise_for_status()
    payload = r.json()
    raw = base64.b64decode(payload["content"]).decode("utf-8")
    return _sanitize_usage(json.loads(raw)), payload.get("sha")


def _kv_usage_key(owner: str, repo: str) -> str:
    return f"mc:{owner}:{repo}:bot_command_usage"


def get_usage_stats(owner: str, repo: str, gh_headers: dict, force_refresh: bool = False) -> dict:
    now = time.monotonic()
    cached = _USAGE_CACHE.get("data")
    if not force_refresh and isinstance(cached, dict) and (now - float(_USAGE_CACHE.get("ts") or 0.0)) < _CACHE_TTL_SEC:
        return cached
    if kv_store.is_kv_configured():
        kv_raw = kv_store.kv_get_json(_kv_usage_key(owner, repo), default=None)
        if isinstance(kv_raw, dict):
            data = _sanitize_usage(kv_raw)
            _USAGE_CACHE["ts"] = now
            _USAGE_CACHE["data"] = data
            return data
    if not _remote_tracking_enabled(gh_headers):
        return cached if isinstance(cached, dict) else _empty_usage()
    try:
        data, _ = _read_usage_with_sha(owner, repo, gh_headers)
        _USAGE_CACHE["ts"] = now
        _USAGE_CACHE["data"] = data
        return data
    except Exception as exc:
        print(f"[warn][command_usage] lettura GitHub usage fallita: {type(exc).__name__}: {str(exc)[:120]}")
        return cached if isinstance(cached, dict) else _empty_usage()


def get_top_commands(usage_data: dict | None, limit: int = 6, only_quick: bool = False) -> list[tuple[dict, int]]:
    counts = (usage_data or {}).get("counts") or {}
    ranked = []
    for idx, item in enumerate(COMMAND_CATALOG):
        cmd = item["cmd"]
        if cmd in META_COMMANDS:
            continue
        if only_quick and not item.get("quick"):
            continue
        cnt = int(counts.get(cmd, 0) or 0)
        if cnt > 0:
            ranked.append((cnt, -idx, item))
    ranked.sort(reverse=True)
    return [(item, cnt) for cnt, _, item in ranked[:limit]]


def build_telegram_commands_payload(usage_data: dict | None = None) -> list[dict]:
    """Ordina i comandi per Telegram setMyCommands: i piu usati in cima, poi il resto per categoria."""
    counts = (usage_data or {}).get("counts") or {}
    used_items = []
    rest_items = []

    for idx, item in enumerate(COMMAND_CATALOG):
        cmd = item["cmd"]
        cnt = int(counts.get(cmd, 0) or 0)
        if cnt > 0 and cmd not in META_COMMANDS:
            used_items.append((cnt, -idx, item))
        else:
            rest_items.append(item)

    used_items.sort(reverse=True)
    ordered = []

    for rank_i, (cnt, _, item) in enumerate(used_items):
        prefix = "⭐ " if rank_i < 5 else ""
        desc = f"{prefix}{item['menu_desc']}"
        if cnt >= 2:
            desc = f"{desc} ({cnt}×)"
        ordered.append({"command": item["cmd"], "description": desc[:256]})

    for item in rest_items:
        ordered.append({"command": item["cmd"], "description": item["menu_desc"][:256]})

    return ordered


def sync_telegram_commands(usage_data: dict | None, tg_post_fn) -> tuple[bool, int]:
    commands = build_telegram_commands_payload(usage_data)
    try:
        r = tg_post_fn("setMyCommands", {"commands": commands})
        ok = True if r is None else (200 <= getattr(r, "status_code", 200) < 300)
        return ok, len(commands)
    except Exception:
        return False, len(commands)


def record_command_usage(raw_cmd: str, owner: str, repo: str, gh_headers: dict, tg_post_fn=None) -> dict | None:
    cmd = normalize_command(raw_cmd)
    if cmd not in CATALOG_BY_CMD or cmd in META_COMMANDS:
        return None

    now_iso = datetime.now(timezone.utc).isoformat()
    cached = _sanitize_usage(_USAGE_CACHE.get("data"))
    prev_top = [it["cmd"] for it, _ in get_top_commands(cached, limit=5)]
    cached["counts"][cmd] = int(cached["counts"].get(cmd, 0)) + 1
    cached["last_used"][cmd] = now_iso
    cached["updated_at"] = now_iso
    _USAGE_CACHE["ts"] = time.monotonic()
    _USAGE_CACHE["data"] = cached

    if kv_store.is_kv_configured():
        kv_key = _kv_usage_key(owner, repo)
        remote_kv = _sanitize_usage(kv_store.kv_get_json(kv_key, default=None))
        prev_kv_top = [it["cmd"] for it, _ in get_top_commands(remote_kv, limit=5)]
        remote_kv["counts"][cmd] = int(remote_kv["counts"].get(cmd, 0)) + 1
        remote_kv["last_used"][cmd] = now_iso
        remote_kv["updated_at"] = now_iso
        if kv_store.kv_set_json(kv_key, remote_kv):
            _USAGE_CACHE["ts"] = time.monotonic()
            _USAGE_CACHE["data"] = remote_kv
            new_top = [it["cmd"] for it, _ in get_top_commands(remote_kv, limit=5)]
            if tg_post_fn and new_top != (prev_kv_top or prev_top):
                sync_telegram_commands(remote_kv, tg_post_fn)
            return remote_kv

    if not _remote_tracking_enabled(gh_headers):
        return cached

    url = contents_url(USAGE_FILE, owner, repo)
    for attempt in range(2):
        try:
            remote_data, sha = _read_usage_with_sha(owner, repo, gh_headers)
            prev_remote_top = [it["cmd"] for it, _ in get_top_commands(remote_data, limit=5)]
            remote_data["counts"][cmd] = int(remote_data["counts"].get(cmd, 0)) + 1
            remote_data["last_used"][cmd] = now_iso
            remote_data["updated_at"] = now_iso

            encoded = base64.b64encode(
                json.dumps(remote_data, indent=2, ensure_ascii=False).encode("utf-8")
            ).decode("utf-8")
            body = {
                "message": f"Update bot command usage ({cmd}) [skip ci]",
                "content": encoded,
                "branch": "main",
            }
            if sha:
                body["sha"] = sha

            put_r = _http_put(url, headers=gh_headers, json=body, timeout=4)
            if put_r.status_code == 409 and attempt == 0:
                time.sleep(0.3)
                continue
            if put_r.status_code in (200, 201):
                _USAGE_CACHE["ts"] = time.monotonic()
                _USAGE_CACHE["data"] = remote_data
                new_top = [it["cmd"] for it, _ in get_top_commands(remote_data, limit=5)]
                if tg_post_fn and new_top != (prev_remote_top or prev_top):
                    sync_telegram_commands(remote_data, tg_post_fn)
                return remote_data
            break
        except Exception:
            break
    return cached


def build_menu_message(usage_data: dict | None = None) -> tuple[str, dict]:
    """Costruisce la dashboard /menu leggibile + tastiera rapida sui comandi piu usati."""
    counts = (usage_data or {}).get("counts") or {}
    top_used = get_top_commands(usage_data, limit=5)

    lines = ["🤖 <b>Dashboard Comandi MusicCreation</b>"]

    if top_used:
        lines.append("\n⭐ <b>Più usati da te</b>")
        for item, cnt in top_used:
            lines.append(f"• /{item['cmd']} <code>({cnt}×)</code> — {html.escape(item['desc'])}")

    for cat_key, cat_title in CATEGORY_HEADERS:
        cat_items = [it for it in COMMAND_CATALOG if it["cat"] == cat_key]
        lines.append(f"\n{cat_title}")
        for it in cat_items:
            cnt = int(counts.get(it["cmd"], 0) or 0)
            badge = f" <code>({cnt}×)</code>" if cnt > 0 else ""
            lines.append(f"• /{it['cmd']}{badge} — {html.escape(it['desc'])}")

    lines.append("\n⚡ <i>Scorciatoie rapide:</i> <code>ok &lt;id&gt;</code> / <code>ko &lt;id&gt;</code> • <code>/ai</code> = <code>/costi</code>")

    # Tastiera inline rapida: top 6 comandi operativi (riempie con i principali default se < 6)
    quick_items = [it for it, _ in get_top_commands(usage_data, limit=6, only_quick=True)]
    seen_q = {it["cmd"] for it in quick_items}
    default_quick = ("pending", "digest", "ytaudit", "costi", "status", "spese")
    for dc in default_quick:
        if len(quick_items) >= 6:
            break
        if dc not in seen_q and dc in CATALOG_BY_CMD:
            quick_items.append(CATALOG_BY_CMD[dc])
            seen_q.add(dc)

    kb_rows = []
    for i in range(0, len(quick_items), 2):
        row = []
        for it in quick_items[i : i + 2]:
            cnt = int(counts.get(it["cmd"], 0) or 0)
            lbl = f"{it['short']} ({cnt})" if cnt > 0 else it["short"]
            row.append({"text": lbl[:28], "callback_data": f"menu_run:{it['cmd']}"})
        kb_rows.append(row)
    kb_rows.append([{"text": "🔄 Aggiorna menu / Telegram", "callback_data": "menu_sync:1"}])

    return "\n".join(lines)[:3900], {"inline_keyboard": kb_rows}
