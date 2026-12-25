"""
Verifica live in sola lettura (0 token AI) dei collegamenti OAuth YouTube (2 canali)
usando esattamente i Secrets di GitHub Actions.
Invia un report schematico HTML su Telegram senza esporre mai token o segreti.
"""
from __future__ import annotations

import html
import os
import sys
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import channels
from core_utils import send_telegram_resilient

TOKEN_URL = "https://oauth2.googleapis.com/token"
TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
YT_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"

YT_REQUIRED_SCOPES = (
    ("https://www.googleapis.com/auth/youtube", "youtube"),
    ("https://www.googleapis.com/auth/youtube.force-ssl", "force-ssl"),
    ("https://www.googleapis.com/auth/yt-analytics.readonly", "analytics"),
)

YOUTUBE_TARGETS = (
    ("channel_b", channels.B(), channels.env_name("YT_REFRESH_TOKEN", "channel_b")),
    ("channel_a", channels.A(), channels.env_name("YT_REFRESH_TOKEN", "channel_a")),
)



def _refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, str, str]:
    """Scambia refresh_token -> access_token. Ritorna (access_token, err_code, err_desc)."""
    try:
        r = requests.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
    except Exception as exc:
        return "", type(exc).__name__, "errore di rete verso Google OAuth"

    data: dict[str, Any] = {}
    try:
        raw = r.json()
        if isinstance(raw, dict):
            data = raw
    except Exception:
        data = {}

    if r.status_code != 200:
        err_code = str(data.get("error") or f"http_{r.status_code}").strip()
        err_desc = str(data.get("error_description") or "").strip()[:120]
        return "", err_code, err_desc

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        return "", "missing_access_token", "access_token vuoto nella risposta Google"
    return access_token, "", ""


def _fetch_granted_scopes(access_token: str) -> set[str] | None:
    """Legge gli scope effettivi dell'access_token via POST (nessun segreto nell'URL)."""
    try:
        r = requests.post(TOKENINFO_URL, data={"access_token": access_token}, timeout=10)
        if r.status_code != 200:
            return None
        raw = r.json()
        if not isinstance(raw, dict):
            return None
        scope_str = str(raw.get("scope") or "").strip()
        return {s.strip() for s in scope_str.split() if s.strip()}
    except Exception:
        return None


def _missing_scope_labels(granted: set[str] | None, required: tuple[tuple[str, str], ...]) -> list[str]:
    if granted is None:
        return []
    return [label for scope_uri, label in required if scope_uri not in granted]


def check_youtube_target(alias: str, label: str, env_name: str, client_id: str, client_secret: str) -> dict[str, Any]:
    refresh_token = os.environ.get(env_name, "").strip()
    if not refresh_token:
        return {
            "kind": "youtube",
            "alias": alias,
            "label": label,
            "env_name": env_name,
            "status": "error",
            "error_code": "missing_token",
            "detail": f"Secret {env_name} mancante",
            "missing_scopes": [],
        }

    access_token, err_code, err_desc = _refresh_access_token(client_id, client_secret, refresh_token)
    if not access_token:
        detail = f"{err_code}: {err_desc}" if err_desc else err_code
        return {
            "kind": "youtube",
            "alias": alias,
            "label": label,
            "env_name": env_name,
            "status": "error",
            "error_code": err_code,
            "detail": detail,
            "missing_scopes": [],
        }

    missing_scopes = _missing_scope_labels(_fetch_granted_scopes(access_token), YT_REQUIRED_SCOPES)
    try:
        r = requests.get(
            YT_CHANNELS_URL,
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        if r.status_code != 200:
            return {
                "kind": "youtube",
                "alias": alias,
                "label": label,
                "env_name": env_name,
                "status": "error",
                "error_code": f"yt_http_{r.status_code}",
                "detail": f"YouTube API HTTP {r.status_code}",
                "missing_scopes": missing_scopes,
            }
        items = (r.json() or {}).get("items") or []
        if not items:
            return {
                "kind": "youtube",
                "alias": alias,
                "label": label,
                "env_name": env_name,
                "status": "warn",
                "error_code": "no_channel",
                "detail": "Token valido ma nessun canale YouTube associato",
                "missing_scopes": missing_scopes,
            }
        first = items[0]
        ch_id = str(first.get("id") or "")
        ch_title = str((first.get("snippet") or {}).get("title") or "(senza nome)")
        status = "warn" if missing_scopes else "ok"
        return {
            "kind": "youtube",
            "alias": alias,
            "label": label,
            "env_name": env_name,
            "status": status,
            "error_code": "",
            "detail": f"{ch_title} ({ch_id})",
            "missing_scopes": missing_scopes,
        }
    except Exception as exc:
        return {
            "kind": "youtube",
            "alias": alias,
            "label": label,
            "env_name": env_name,
            "status": "error",
            "error_code": type(exc).__name__,
            "detail": f"Errore chiamata YouTube API ({type(exc).__name__})",
            "missing_scopes": missing_scopes,
        }


def run_all_checks() -> dict[str, Any]:
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return {
            "client_configured": False,
            "youtube": [],
        }
    yt_res = [
        check_youtube_target(alias, label, env_name, client_id, client_secret)
        for alias, label, env_name in YOUTUBE_TARGETS
    ]
    return {
        "client_configured": True,
        "youtube": yt_res,
    }


def format_telegram_report(report: dict[str, Any]) -> str:
    if not report.get("client_configured"):
        return (
            "🔌 <b>Verifica Collegamenti YouTube</b>\n\n"
            "❌ <code>YT_CLIENT_ID</code> o <code>YT_CLIENT_SECRET</code> mancanti nei GitHub Actions Secrets.\n"
            "👉 Esegui <code>/refreshtoken sync</code> per allinearli da Vercel."
        )

    yt_items = report.get("youtube") or []
    all_items = list(yt_items)
    n_ok = sum(1 for x in all_items if x.get("status") == "ok")
    n_warn = sum(1 for x in all_items if x.get("status") == "warn")
    n_err = sum(1 for x in all_items if x.get("status") == "error")
    tot = len(all_items)

    if n_err == 0 and n_warn == 0:
        header = f"✅ <b>Collegamenti OAuth OK ({n_ok}/{tot})</b>"
    elif n_err == 0:
        header = f"⚠️ <b>Collegamenti OAuth attivi con avvisi ({n_ok}/{tot} completi, {n_warn} scope parziali)</b>"
    else:
        header = f"🚨 <b>Verifica Collegamenti OAuth: {n_ok}/{tot} OK, {n_err} in errore</b>"

    def _fmt_item(it: dict[str, Any]) -> str:
        icon = {"ok": "✅", "warn": "⚠️"}.get(str(it.get("status")), "❌")
        lbl = html.escape(str(it.get("label") or it.get("alias") or ""))
        det = html.escape(str(it.get("detail") or ""))
        miss = it.get("missing_scopes") or []
        scope_note = f" • <i>scope mancanti: {html.escape(', '.join(miss))}</i>" if miss else ""
        return f"• {icon} <b>{lbl}</b>: {det}{scope_note}"

    lines = [header, "", "🎬 <b>YouTube (2 canali)</b>"]
    lines.extend(_fmt_item(it) for it in yt_items)

    hints: list[str] = []
    if any(x.get("error_code") == "unauthorized_client" for x in all_items):
        hints.append("• <code>unauthorized_client</code>: esegui <code>/refreshtoken sync</code> per allineare il Client OAuth da Vercel a GitHub.")
    bad_yt = [x["alias"] for x in yt_items if x.get("status") != "ok"]
    if bad_yt:
        cmds = " / ".join(f"<code>/refreshtoken {html.escape(a)}</code>" for a in bad_yt)
        hints.append(f"• YouTube da aggiornare: {cmds}")

    if hints:
        lines.append("")
        lines.append("🛠️ <b>Azioni consigliate</b>")
        lines.extend(hints)

    return "\n".join(lines)


def main() -> int:
    report = run_all_checks()
    msg = format_telegram_report(report)
    print(msg)
    send_telegram_resilient(msg, log_prefix="CheckOAuthTokens")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
