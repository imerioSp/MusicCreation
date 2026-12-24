"""YouTube & Gmail OAuth refresh-token web flow for Telegram /refreshtoken (Modalità B).

Security:
- state is HMAC-signed (YT_OAUTH_STATE_SECRET) with short TTL and target bound.
- /yt-auth/start and the Telegram command are admin-only; callback validates state.
- On callback, automatically syncs the new refresh token to GitHub Actions Secrets
  (and Vercel Environment Variables for YouTube targets); never logs or sends the token to Telegram.
- For Gmail targets, verifies the real authorized Gmail address e warns (non blocca)
  se non corrisponde alla casella attesa; il token viene comunque salvato.
  Se impostata la variabile d'ambiente GMAIL_ENFORCE_IDENTITY=1/true/on, il callback
  blocca (HTTP 400) quando la casella autorizzata differisce da quella attesa.
- Shows the raw token once ONLY as manual fallback if auto-sync is incomplete.
"""

from __future__ import annotations

import threading
import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from api import channels, kv_store
from api.gmail_config import build_alias_map, build_targets, get_accounts

import requests
from flask import Response, request

from api.webhook_constants import OWNER, REPO

YT_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
ALLOWED_YT_CHANNELS = channels.SLOTS

GMAIL_TARGETS: dict[str, dict[str, str]] = build_targets()

_GMAIL_ALIAS_MAP: dict[str, str] = build_alias_map()

YT_STATE_TTL_SECONDS = 10 * 60
YT_OAUTH_STATE_SECRET_ENV = "YT_OAUTH_STATE_SECRET"


def _wh():
    from api import webhook

    return webhook


def _normalize_channel(value: str) -> str:
    """Slot canonico se ``value`` è il nome o un alias di canale; altrimenti il testo minuscolo."""
    raw = str(value or "").strip().lower()
    for slot in channels.SLOTS:
        if raw in channels.terms(slot):
            return slot
    return raw


def normalize_oauth_target(value: str) -> str:
    raw = _normalize_channel(value)
    if raw in ALLOWED_YT_CHANNELS:
        return raw
    return _GMAIL_ALIAS_MAP.get(raw, raw)


def is_allowed_channel(channel: str) -> bool:
    return _normalize_channel(channel) in ALLOWED_YT_CHANNELS


def is_allowed_gmail_target(target: str) -> bool:
    """Consente solo i target Gmail configurati (GMAIL_ACCOUNTS o i default)."""
    return normalize_oauth_target(target) in GMAIL_TARGETS


def is_allowed_oauth_target(target: str) -> bool:
    norm = normalize_oauth_target(target)
    return norm in ALLOWED_YT_CHANNELS or is_allowed_gmail_target(norm)


def scopes_for_target(target: str) -> list[str]:
    if is_allowed_gmail_target(target):
        return list(GMAIL_SCOPES)
    return list(SCOPES)


def env_name_for_channel_refresh_token(channel: str) -> str:
    norm = normalize_oauth_target(channel)
    if norm in ALLOWED_YT_CHANNELS:
        return channels.env_name("YT_REFRESH_TOKEN", norm)
    if norm in GMAIL_TARGETS:
        return GMAIL_TARGETS[norm]["secret"]
    raise ValueError(f"Canale/account non supportato: {channel!r}")


def build_web_client_config(client_id: str, client_secret: str, redirect_uri: str) -> dict:
    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }


def build_google_oauth_flow(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    *,
    state: str | None = None,
    scopes: list[str] | None = None,
):
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        build_web_client_config(client_id, client_secret, redirect_uri),
        scopes=scopes or SCOPES,
        state=state,
    )
    flow.redirect_uri = redirect_uri
    return flow


def verify_channel_identity(creds) -> dict | None:
    """Restituisce id e titolo del canale YouTube dell'account autorizzato."""
    from googleapiclient.discovery import build

    service = build("youtube", "v3", credentials=creds, cache_discovery=False)
    response = service.channels().list(part="snippet", mine=True).execute()
    items = response.get("items") or []
    if not items:
        return None
    first = items[0]
    snippet = first.get("snippet") or {}
    return {
        "id": str(first.get("id") or ""),
        "title": str(snippet.get("title") or ""),
    }


def verify_gmail_identity(creds) -> dict | None:
    """Restituisce l'indirizzo email reale della casella Gmail autorizzata."""
    from googleapiclient.discovery import build

    service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = service.users().getProfile(userId="me").execute()
    email_addr = str((profile or {}).get("emailAddress") or "").strip().lower()
    if not email_addr:
        return None
    return {"email": email_addr}


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def gmail_identity_enforced() -> bool:
    """Verifica identità Gmail attiva di default; si disattiva solo con 0/false/off."""
    return str(os.environ.get("GMAIL_ENFORCE_IDENTITY", "")).strip().lower() not in ("0", "false", "off")


_USED_NONCES: dict[str, float] = {}
_NONCE_LOCK = threading.Lock()


def consume_state_nonce(nonce: str) -> bool:
    """True solo al primo uso del nonce (KV se configurato, altrimenti memoria del processo)."""
    if not nonce:
        return False
    key = f"mc:oauth-nonce:{nonce}"
    ttl = YT_STATE_TTL_SECONDS + 120
    if kv_store.is_kv_configured():
        return kv_store.kv_set_nx_json(key, {"used": True}, ttl) is True
    now = time.time()
    with _NONCE_LOCK:
        for old, exp in list(_USED_NONCES.items()):
            if exp <= now:
                _USED_NONCES.pop(old, None)
        if key in _USED_NONCES:
            return False
        _USED_NONCES[key] = now + ttl
    return True


def _get_state_secret() -> str:
    return str(os.environ.get(YT_OAUTH_STATE_SECRET_ENV) or "").strip()


def _get_redirect_uri() -> str:
    """Redirect URI OAuth: esplicito o derivato da PUBLIC_BASE_URL; nessun default."""
    explicit = str(os.environ.get("YT_OAUTH_REDIRECT_URI") or "").strip()
    if explicit:
        return explicit
    base = str(os.environ.get("YT_OAUTH_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if base:
        return f"{base}/yt-auth/callback"
    raise RuntimeError("Configura YT_OAUTH_REDIRECT_URI o PUBLIC_BASE_URL: nessun dominio predefinito.")


def _default_gmail_target() -> str:
    """Primo target Gmail disponibile (per credenziali OAuth comuni)."""
    targets = build_targets()
    for preferred in ("gmail_account1", "gmail_i1"):
        if preferred in targets:
            return preferred
    return next(iter(targets), "")


def _get_client_creds(target: str = "") -> tuple[str, str]:
    if is_allowed_gmail_target(target):
        g_id = str(os.environ.get("GMAIL_CLIENT_ID") or "").strip()
        g_sec = str(os.environ.get("GMAIL_CLIENT_SECRET") or "").strip()
        if g_id and g_sec:
            return g_id, g_sec

    client_id = str(os.environ.get("YT_CLIENT_ID") or "").strip()
    client_secret = str(os.environ.get("YT_CLIENT_SECRET") or "").strip()
    if client_id and client_secret:
        return client_id, client_secret

    raw_json = str(os.environ.get("YT_OAUTH_CLIENT_JSON") or "").strip()
    if raw_json:
        try:
            data = json.loads(raw_json)
        except Exception:
            data = None
        if isinstance(data, dict):
            block = data.get("web") or data.get("installed") or data
            if isinstance(block, dict):
                cid = str(block.get("client_id") or "").strip()
                csec = str(block.get("client_secret") or "").strip()
                if cid and csec:
                    return cid, csec
    return "", ""


def _configured_channel_ids() -> dict[str, str]:
    return {
        "channel_b": str(os.environ.get(channels.env_name("YT_CHANNEL_ID", "channel_b")) or "").strip(),
        "channel_a": str(os.environ.get(channels.env_name("YT_CHANNEL_ID", "channel_a")) or "").strip(),
    }


def _existing_channel_identity(target: str) -> dict | None:
    """Identità del canale già collegato a target, ricavata dal refresh token attuale."""
    env_name = env_name_for_channel_refresh_token(target)
    refresh_token = str(os.environ.get(env_name) or "").strip()
    if not refresh_token:
        return None
    client_id, client_secret = _get_client_creds(target)
    if not client_id or not client_secret:
        return None
    try:
        from google.oauth2.credentials import Credentials

        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
        )
        return verify_channel_identity(creds)
    except Exception:
        return None


def expected_channel_identity(target: str) -> dict | None:
    """Identità attesa per target: ID esplicito da env, altrimenti canale già collegato."""
    norm = normalize_oauth_target(target)
    env_id = _configured_channel_ids().get(norm, "")
    if env_id:
        return {"id": env_id, "title": "", "source": "env"}
    info = _existing_channel_identity(target)
    if info:
        return {**info, "source": "existing_token"}
    return None


def sign_state(
    channel: str,
    user_id: str,
    *,
    secret: str,
    now: int | None = None,
    ttl: int = YT_STATE_TTL_SECONDS,
    code_verifier: str | None = None,
) -> str:
    if not secret:
        raise ValueError("Missing state secret")
    norm = normalize_oauth_target(channel)
    if not is_allowed_oauth_target(norm):
        raise ValueError("Invalid channel")
    ts = int(time.time() if now is None else now)
    payload: dict[str, Any] = {
        "c": norm,
        "u": str(user_id or ""),
        "iat": ts,
        "exp": ts + int(ttl),
        "n": secrets.token_urlsafe(12),
    }
    cv = str(code_verifier or "").strip()
    if cv:
        payload["cv"] = cv
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return payload_b64 + "." + _b64url_encode(sig)


def verify_state(token: str, *, secret: str, now: int | None = None) -> dict[str, Any]:
    if not secret:
        raise ValueError("Missing state secret")
    raw = str(token or "").strip()
    if not raw or "." not in raw:
        raise ValueError("Malformed state")
    payload_b64, sig_b64 = raw.rsplit(".", 1)
    if not payload_b64 or not sig_b64:
        raise ValueError("Malformed state")
    expected = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        got = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ValueError("Malformed state") from exc
    if not hmac.compare_digest(expected, got):
        raise ValueError("Invalid state signature")
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed state payload") from exc
    if not isinstance(payload, dict):
        raise ValueError("Malformed state payload")
    norm = normalize_oauth_target(payload.get("c") or "")
    if not is_allowed_oauth_target(norm):
        raise ValueError("Invalid channel")
    exp = int(payload.get("exp") or 0)
    iat = int(payload.get("iat") or 0)
    ts = int(time.time() if now is None else now)
    if exp <= ts:
        raise ValueError("State expired")
    if iat > ts + 60:
        raise ValueError("Invalid state time")
    if exp - iat > YT_STATE_TTL_SECONDS + 60:
        raise ValueError("Invalid state ttl")
    payload["c"] = norm
    return payload


def _encrypt_github_secret(public_key_b64: str, secret_value: str) -> str:
    """Cifra un secret per GitHub Actions (libsodium SealedBox via PyNaCl)."""
    from nacl import encoding, public

    pk = public.PublicKey(public_key_b64.encode("utf-8"), encoding.Base64Encoder())
    sealed = public.SealedBox(pk).encrypt(secret_value.encode("utf-8"))
    return base64.b64encode(sealed).decode("ascii")


def update_github_actions_secret(secret_name: str, secret_value: str) -> tuple[bool, str]:
    """Aggiorna un GitHub Actions Secret sul repository MusicCreation."""
    wh = _wh()
    gh_token = str(
        os.environ.get("GITHUB_SECRETS_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or getattr(wh, "GITHUB_TOKEN", "")
        or ""
    ).strip()
    if not gh_token or gh_token == "ghp_test":
        return False, "GITHUB_SECRETS_TOKEN / GITHUB_TOKEN non configurato"

    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    base = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/secrets"
    try:
        r_pk = requests.get(f"{base}/public-key", headers=headers, timeout=10)
        if r_pk.status_code != 200:
            return False, f"GitHub public-key HTTP {r_pk.status_code}"
        pk_data = r_pk.json() or {}
        key_id = str(pk_data.get("key_id") or "").strip()
        key_b64 = str(pk_data.get("key") or "").strip()
        if not key_id or not key_b64:
            return False, "Risposta public-key GitHub incompleta"

        encrypted_val = _encrypt_github_secret(key_b64, secret_value)
        r_put = requests.put(
            f"{base}/{secret_name}",
            headers=headers,
            json={"encrypted_value": encrypted_val, "key_id": key_id},
            timeout=10,
        )
        if r_put.status_code in (201, 204):
            return True, "Aggiornato su GitHub Actions Secrets"
        return False, f"GitHub PUT secret HTTP {r_put.status_code}"
    except Exception as exc:
        print(f"[yt_auth_sync] github_secret_error type={type(exc).__name__}")
        return False, f"Errore GitHub Secrets ({type(exc).__name__})"


def update_vercel_env_var(env_name: str, secret_value: str) -> tuple[bool, str]:
    """Aggiorna (upsert) una Environment Variable encrypted su Vercel e opzionalmente lancia il redeploy."""
    vercel_token = str(os.environ.get("VERCEL_TOKEN") or "").strip()
    project_id = str(os.environ.get("VERCEL_PROJECT_ID") or "").strip()
    team_id = str(os.environ.get("VERCEL_TEAM_ID") or "").strip()
    deploy_hook = str(os.environ.get("VERCEL_DEPLOY_HOOK_URL") or "").strip()

    if not vercel_token or not project_id:
        return False, "VERCEL_TOKEN o VERCEL_PROJECT_ID non configurato"

    params = {"upsert": "true"}
    if team_id:
        params["teamId"] = team_id
    url = f"https://api.vercel.com/v10/projects/{project_id}/env?{urlencode(params)}"
    headers = {
        "Authorization": f"Bearer {vercel_token}",
        "Content-Type": "application/json",
    }
    payload = {
        "key": env_name,
        "value": secret_value,
        "type": "encrypted",
        "target": ["production", "preview"],
    }
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=10)
        if r.status_code not in (200, 201):
            return False, f"Vercel env HTTP {r.status_code}"

        redeploy_note = ""
        if deploy_hook.startswith("https://"):
            try:
                rh = requests.post(deploy_hook, timeout=8)
                redeploy_note = " + redeploy avviato" if rh.status_code in (200, 201, 202) else f" (hook HTTP {rh.status_code})"
            except Exception as exc:
                redeploy_note = f" (hook fallito: {type(exc).__name__})"
        return True, f"Aggiornato su Vercel{redeploy_note}"
    except Exception as exc:
        print(f"[yt_auth_sync] vercel_env_error type={type(exc).__name__}")
        return False, f"Errore Vercel API ({type(exc).__name__})"


def sync_oauth_client_secrets_to_github(client_id: str, client_secret: str) -> dict[str, dict[str, Any]]:
    """Allinea YT_CLIENT_ID e YT_CLIENT_SECRET su GitHub Actions con il client OAuth attivo su Vercel."""
    cid = str(client_id or "").strip()
    csec = str(client_secret or "").strip()
    if not cid or not csec:
        return {
            "client_id": {"ok": False, "detail": "Client ID OAuth mancante su Vercel"},
            "client_secret": {"ok": False, "detail": "Client Secret OAuth mancante su Vercel"},
        }
    id_ok, id_msg = update_github_actions_secret("YT_CLIENT_ID", cid)
    sec_ok, sec_msg = update_github_actions_secret("YT_CLIENT_SECRET", csec)
    return {
        "client_id": {"ok": id_ok, "detail": id_msg},
        "client_secret": {"ok": sec_ok, "detail": sec_msg},
    }


def sync_vercel_token_secrets_to_github() -> dict[str, dict[str, Any]]:
    """Allinea VERCEL_TOKEN (e opzionalmente VERCEL_TEAM_ID) da Vercel verso GitHub Actions Secrets."""
    vercel_token = str(os.environ.get("VERCEL_TOKEN") or "").strip()
    team_id = str(os.environ.get("VERCEL_TEAM_ID") or "").strip()
    if not vercel_token:
        return {
            "vercel_token": {"ok": False, "detail": "VERCEL_TOKEN non configurato su Vercel"},
            "vercel_team_id": {"ok": False, "skipped": True, "detail": "non eseguito"},
        }
    tok_ok, tok_msg = update_github_actions_secret("VERCEL_TOKEN", vercel_token)
    if team_id:
        tm_ok, tm_msg = update_github_actions_secret("VERCEL_TEAM_ID", team_id)
        team_res: dict[str, Any] = {"ok": tm_ok, "skipped": False, "detail": tm_msg}
    else:
        team_res = {"ok": True, "skipped": True, "detail": "non impostato su Vercel (account personale)"}
    return {
        "vercel_token": {"ok": tok_ok, "detail": tok_msg},
        "vercel_team_id": team_res,
    }


def sync_refresh_token_targets(env_name: str, refresh_token: str) -> dict[str, dict[str, Any]]:
    """Sincronizza automaticamente il refresh token YouTube su GitHub Actions Secrets e Vercel."""
    gh_ok, gh_msg = update_github_actions_secret(env_name, refresh_token)
    vc_ok, vc_msg = update_vercel_env_var(env_name, refresh_token)
    return {
        "github": {"ok": gh_ok, "detail": gh_msg},
        "vercel": {"ok": vc_ok, "detail": vc_msg},
    }


def _html_page(title: str, body_html: str, *, status: int = 200) -> Response:
    doc = f"""<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 24px; line-height: 1.45; color: #111; background: #f7f7f8; }}
    .card {{ max-width: 860px; margin: 0 auto; background: #fff; border: 1px solid #ddd; border-radius: 12px; padding: 20px; }}
    code, pre {{ background: #f1f1f3; border-radius: 8px; padding: 2px 6px; }}
    pre {{ padding: 12px; overflow-x: auto; white-space: pre-wrap; word-break: break-all; }}
    .warn {{ color: #8a1f11; font-weight: 600; }}
    .ok {{ color: #14532d; font-weight: 600; }}
    .muted {{ color: #555; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{html.escape(title)}</h1>
    {body_html}
  </div>
</body>
</html>"""
    resp = Response(doc, status=status, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def build_start_url(base_url: str, channel: str, state: str) -> str:
    base = str(base_url or "").rstrip("/")
    q = urlencode({"channel": channel, "state": state})
    return f"{base}/yt-auth/start?{q}"


def _external_base_url() -> str:
    configured = str(os.environ.get("YT_OAUTH_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    root = str(request.url_root or "").strip()
    return root.rstrip("/")


def handle_refreshtoken_command(chat_id: int | str, text: str, user_id: str) -> None:
    wh = _wh()
    parts = str(text or "").strip().split()
    arg = _normalize_channel(parts[1]) if len(parts) == 2 else ""

    if len(parts) != 2 or (arg not in ("gmail", "sync", "check", "test", "vercel", "syncvercel") and not is_allowed_oauth_target(arg)):
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "Uso:\n"
                "• YouTube: /refreshtoken <channel_a|channel_b>\n"
                "• Gmail (tutte e 4): /refreshtoken gmail\n"
                "• Gmail singola: /refreshtoken <account1|account2|account3|account4>\n"
                "• Allinea Client OAuth (Vercel → GitHub): /refreshtoken sync\n"
                "• Copia VERCEL_TOKEN (Vercel → GitHub): /refreshtoken vercel\n"
                "• Verifica collegamenti YT & Gmail: /refreshtoken check (oppure /checktokens)\n"
                "  (sono accettati anche gli alias legacy configurati)\n\n"
                "Genera link OAuth sicuri (solo admin, validi 10 min) con auto-sync su GitHub Actions Secrets (e Vercel per YouTube)."
            ),
        })
        return

    if arg in ("check", "test"):
        dispatch_url = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/check_oauth_tokens.yml/dispatches"
        try:
            r = wh._http_post(dispatch_url, headers=wh._gh_headers(), json={"ref": "main"}, timeout=10)
            if r.status_code == 204:
                msg = (
                    "🔌 <b>Verifica collegamenti YouTube &amp; Gmail avviata!</b>\n"
                    "Sto testando i 2 canali YouTube e le 4 caselle Gmail con i Secrets di GitHub Actions "
                    "(0 token AI). Riceverai il report tra ~15-20 secondi."
                )
            else:
                msg = f"❌ Errore avvio verifica collegamenti (HTTP {r.status_code})."
        except Exception as exc:
            msg = f"❌ Errore avvio verifica collegamenti ({type(exc).__name__})."
        wh.tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})
        return

    if arg in ("vercel", "syncvercel"):
        vres = sync_vercel_token_secrets_to_github()
        tok_ok = bool(vres["vercel_token"]["ok"])
        tm_res = vres["vercel_team_id"]
        tok_icon = "✅" if tok_ok else "⚠️"
        lines = [
            "🔄 <b>Sync Vercel Token (Vercel → GitHub Actions)</b>",
            f"• {tok_icon} <code>VERCEL_TOKEN</code>: {html.escape(str(vres['vercel_token']['detail']))}",
        ]
        if not tm_res.get("skipped"):
            tm_icon = "✅" if tm_res.get("ok") else "⚠️"
            lines.append(f"• {tm_icon} <code>VERCEL_TEAM_ID</code>: {html.escape(str(tm_res['detail']))}")
        else:
            lines.append(f"• ℹ️ <code>VERCEL_TEAM_ID</code>: {html.escape(str(tm_res['detail']))}")
        if tok_ok:
            lines.append("\nIl workflow di pulizia deploy Vercel (&gt;3gg) ora è pronto su GitHub Actions (nessun segreto esposto).")
        else:
            lines.append("\nVerifica che <code>VERCEL_TOKEN</code> e <code>GITHUB_SECRETS_TOKEN</code>/<code>GITHUB_TOKEN</code> siano configurati su Vercel.")
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
        })
        return

    if arg == "sync":
        client_id, client_secret = _get_client_creds(_default_gmail_target())
        if not client_id or not client_secret:
            wh.tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "Configurazione mancante: credenziali OAuth Google (YT_CLIENT_ID/YT_CLIENT_SECRET) non disponibili su Vercel.",
            })
            return
        res = sync_oauth_client_secrets_to_github(client_id, client_secret)
        id_ok = bool(res["client_id"]["ok"])
        sec_ok = bool(res["client_secret"]["ok"])
        id_icon = "✅" if id_ok else "⚠️"
        sec_icon = "✅" if sec_ok else "⚠️"
        extra_note = ""
        g_id = str(os.environ.get("GMAIL_CLIENT_ID") or "").strip()
        yt_id = str(os.environ.get("YT_CLIENT_ID") or "").strip()
        if g_id and yt_id and g_id != yt_id:
            extra_note = "\n\n⚠️ <i>Nota: su Vercel GMAIL_CLIENT_ID differisce da YT_CLIENT_ID; sincronizzato il client usato per Gmail.</i>"
        if id_ok and sec_ok:
            footer = "\n\nOra rilancia /digest per verificare le 4 caselle Gmail (nessun segreto esposto)."
        else:
            footer = "\n\nVerifica che GITHUB_SECRETS_TOKEN o GITHUB_TOKEN su Vercel abbia permesso Secrets: Read & write."
        vercel_lines = ""
        if str(os.environ.get("VERCEL_TOKEN") or "").strip():
            vres = sync_vercel_token_secrets_to_github()
            v_icon = "✅" if vres["vercel_token"]["ok"] else "⚠️"
            vercel_lines = f"\n• {v_icon} <code>VERCEL_TOKEN</code>: {html.escape(str(vres['vercel_token']['detail']))}"
            if not vres["vercel_team_id"].get("skipped"):
                t_icon = "✅" if vres["vercel_team_id"]["ok"] else "⚠️"
                vercel_lines += f"\n• {t_icon} <code>VERCEL_TEAM_ID</code>: {html.escape(str(vres['vercel_team_id']['detail']))}"
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "🔄 <b>Sync Credenziali (Vercel → GitHub Actions)</b>\n"
                f"• {id_icon} <code>YT_CLIENT_ID</code>: {html.escape(str(res['client_id']['detail']))}\n"
                f"• {sec_icon} <code>YT_CLIENT_SECRET</code>: {html.escape(str(res['client_secret']['detail']))}"
                f"{vercel_lines}{extra_note}{footer}"
            ),
            "parse_mode": "HTML",
        })
        return

    secret = _get_state_secret()
    if not secret:
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "Configurazione mancante: YT_OAUTH_STATE_SECRET non impostato su Vercel.",
        })
        return

    base = _external_base_url()

    # Scorciatoia: /refreshtoken gmail -> genera tutti e 4 i link OAuth Gmail in un solo messaggio
    if arg == "gmail":
        client_id, client_secret = _get_client_creds(_default_gmail_target())
        if not client_id or not client_secret:
            wh.tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "Configurazione mancante: credenziali OAuth Google (YT_CLIENT_ID/YT_CLIENT_SECRET) non disponibili.",
            })
            return
        lines = [
            "📬 <b>Rigenerazione 4 refresh token Gmail</b> (validi 10 minuti).",
            "Apri ogni link (preferibilmente in incognito), conferma i permessi Gmail e il callback aggiornerà automaticamente il relativo <b>GitHub Actions Secret</b>:\n",
        ]
        for key, meta in GMAIL_TARGETS.items():
            state = sign_state(key, str(user_id), secret=secret)
            url = build_start_url(base, key, state)
            lines.append(
                f"• <b>{html.escape(meta['email'])}</b> (<code>{html.escape(meta['secret'])}</code>)\n"
                f"  👉 <a href=\"{html.escape(url, quote=True)}\">Autorizza {html.escape(meta['alias'])}</a>"
            )
        lines.append("\n<i>I token non vengono mai inviati su Telegram né salvati in log.</i>")
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })
        return

    target = normalize_oauth_target(arg)
    client_id, client_secret = _get_client_creds(target)
    if not client_id or not client_secret:
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "Configurazione mancante: credenziali OAuth YouTube (YT_CLIENT_ID/YT_CLIENT_SECRET) non disponibili.",
        })
        return

    try:
        state = sign_state(target, str(user_id), secret=secret)
    except Exception:
        wh.tg_post("sendMessage", {"chat_id": chat_id, "text": "Errore generazione link OAuth (state non valido)."})
        return

    start_url = build_start_url(base, target, state)
    env_name = env_name_for_channel_refresh_token(target)

    if is_allowed_gmail_target(target):
        meta = GMAIL_TARGETS.get(target) or {"email": target}
        msg_text = (
            f"📬 Rigenerazione refresh token Gmail per <b>{html.escape(meta['email'])}</b>.\n"
            f"1) Apri il link (valido 10 minuti, preferibilmente in incognito).\n"
            f"2) Completa il consenso Google scegliendo esattamente <b>{html.escape(meta['email'])}</b>.\n"
            f"3) Il callback aggiornerà automaticamente <code>{html.escape(env_name)}</code> su GitHub Actions Secrets.\n"
            f"4) Il token non viene mai inviato su Telegram.\n\n"
            f"<a href=\"{html.escape(start_url, quote=True)}\">Apri consenso Google OAuth (Gmail)</a>"
        )
    else:
        msg_text = (
            f"Rigenerazione refresh token YouTube per <b>{html.escape(target)}</b>.\n"
            f"1) Apri il link (valido 10 minuti).\n"
            f"2) Completa il consenso Google nel browser scegliendo il canale <b>{html.escape(target)}</b>.\n"
            f"3) Il callback aggiornerà automaticamente <code>{html.escape(env_name)}</code> su GitHub Actions Secrets e Vercel (con fallback manuale solo se manca una configurazione).\n"
            f"4) Il token non viene mai inviato su Telegram.\n\n"
            f"<a href=\"{html.escape(start_url, quote=True)}\">Apri consenso Google OAuth</a>"
        )

    wh.tg_post("sendMessage", {
        "chat_id": chat_id,
        "text": msg_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    })


def yt_auth_start():
    wh = _wh()
    target = normalize_oauth_target(request.args.get("channel") or "")
    state = str(request.args.get("state") or "").strip()
    secret = _get_state_secret()
    if not secret:
        return _html_page("Configurazione mancante", '<p class="warn">YT_OAUTH_STATE_SECRET non configurato.</p>', status=500)

    try:
        payload = verify_state(state, secret=secret)
    except Exception:
        return _html_page("Link non valido", '<p class="warn">State non valido o scaduto. Richiedi un nuovo /refreshtoken da Telegram.</p>', status=400)

    state_uid = str(payload.get("u") or "")
    if not wh._is_authorized(state_uid):
        return _html_page("Non autorizzato", '<p class="warn">Utente non autorizzato.</p>', status=403)

    if target != payload.get("c"):
        return _html_page("Richiesta non valida", '<p class="warn">Canale/account non coerente con lo state.</p>', status=400)

    client_id, client_secret = _get_client_creds(target)
    if not client_id or not client_secret:
        return _html_page("Configurazione mancante", '<p class="warn">Credenziali OAuth Google mancanti.</p>', status=500)

    try:
        redirect_uri = _get_redirect_uri()
    except RuntimeError as exc:
        return _html_page("Configurazione mancante", f'<p class="warn">{exc}</p>', status=500)
    target_scopes = scopes_for_target(target)
    try:
        flow = build_google_oauth_flow(client_id, client_secret, redirect_uri, state=state, scopes=target_scopes)
        code_verifier = str(getattr(flow, "code_verifier", None) or "").strip() or secrets.token_urlsafe(48)
        flow.code_verifier = code_verifier
        state_with_cv = sign_state(target, state_uid, secret=secret, code_verifier=code_verifier)
        auth_kwargs: dict[str, Any] = {
            "access_type": "offline",
            "prompt": "consent",
            "state": state_with_cv,
        }
        if is_allowed_gmail_target(target):
            meta = GMAIL_TARGETS.get(target)
            if meta and meta.get("email"):
                auth_kwargs["login_hint"] = meta["email"]
        auth_url, _ = flow.authorization_url(**auth_kwargs)
    except Exception as e:
        print(f"[yt_auth_start] oauth_flow_error type={type(e).__name__} code={getattr(e, 'error', '')}")
        return _html_page("Errore OAuth", '<p class="warn">Impossibile avviare il flusso OAuth. Controlla la configurazione.</p>', status=500)

    resp = Response(status=302, mimetype="text/html")
    resp.headers["Location"] = auth_url
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _mask_channel_title(title: str) -> str:
    t = str(title or "").strip()
    return t if t else "(sconosciuto)"


def yt_auth_callback():
    wh = _wh()
    state = str(request.args.get("state") or "").strip()
    secret = _get_state_secret()
    if not secret:
        return _html_page("Configurazione mancante", '<p class="warn">YT_OAUTH_STATE_SECRET non configurato.</p>', status=500)

    try:
        payload = verify_state(state, secret=secret)
    except Exception:
        return _html_page("Link non valido", '<p class="warn">State non valido o scaduto. Richiedi un nuovo /refreshtoken da Telegram.</p>', status=400)

    state_uid = str(payload.get("u") or "")
    if not wh._is_authorized(state_uid):
        return _html_page("Non autorizzato", '<p class="warn">Utente non autorizzato.</p>', status=403)

    target = normalize_oauth_target(payload.get("c") or "")
    if not is_allowed_oauth_target(target):
        return _html_page("Richiesta non valida", '<p class="warn">Canale/account non valido.</p>', status=400)

    err = str(request.args.get("error") or "").strip()
    if err:
        safe_err = html.escape(err[:80])
        return _html_page(
            "Consenso non completato",
            f'<p class="warn">Google ha restituito un errore: <code>{safe_err}</code>.</p>'
            "<p>Richiedi un nuovo /refreshtoken da Telegram e riprova.</p>",
            status=400,
        )

    code = str(request.args.get("code") or "").strip()
    if not code:
        return _html_page("Richiesta non valida", '<p class="warn">Parametro code mancante.</p>', status=400)

    client_id, client_secret = _get_client_creds(target)
    if not client_id or not client_secret:
        return _html_page("Configurazione mancante", '<p class="warn">Credenziali OAuth Google mancanti.</p>', status=500)

    try:
        redirect_uri = _get_redirect_uri()
    except RuntimeError as exc:
        return _html_page("Configurazione mancante", f'<p class="warn">{exc}</p>', status=500)
    target_scopes = scopes_for_target(target)
    if not consume_state_nonce(str(payload.get("n") or "")):
        return _html_page("Link già usato", '<p class="warn">Questo link è monouso. Richiedi un nuovo /refreshtoken.</p>', status=400)

    try:
        os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
        flow = build_google_oauth_flow(client_id, client_secret, redirect_uri, state=state, scopes=target_scopes)
        code_verifier = str(payload.get("cv") or "").strip()
        if code_verifier:
            flow.code_verifier = code_verifier
        flow.fetch_token(code=code)
        refresh_token = (flow.credentials.refresh_token or "").strip()
        if not refresh_token:
            raise RuntimeError("missing refresh token")
    except Exception as e:
        err_type = type(e).__name__
        err_code = str(getattr(e, "error", "") or "").strip()[:60]
        print(f"[yt_auth_callback] token_exchange_error type={err_type} code={err_code}")
        detail = f"{err_type} ({err_code})" if err_code else err_type
        return _html_page(
            "Scambio token fallito",
            '<p class="warn">Impossibile completare lo scambio OAuth. Richiedi un nuovo /refreshtoken e riprova.</p>'
            f'<p class="muted">Dettaglio tecnico: <code>{html.escape(detail)}</code></p>',
            status=400,
        )

    env_name = env_name_for_channel_refresh_token(target)

    # --- RAMO GMAIL: salva il refresh token per qualsiasi casella autorizzata ---
    if is_allowed_gmail_target(target):
        meta = GMAIL_TARGETS.get(target)
        expected_email = (meta or {}).get("email", "").lower() if meta else ""
        gmail_info = None
        try:
            gmail_info = verify_gmail_identity(flow.credentials)
        except Exception:
            gmail_info = None

        authorized_email = str((gmail_info or {}).get("email") or "").strip().lower()

        # Blocco opzionale di identità: quando GMAIL_ENFORCE_IDENTITY è "1"/"true"/"on",
        # impedisce il salvataggio se la casella autorizzata differisce da quella attesa.
        enforce_identity = gmail_identity_enforced()
        if enforce_identity and (not authorized_email or authorized_email != expected_email):
            if not authorized_email:
                return _html_page(
                    "Verifica Gmail non disponibile",
                    '<p class="warn">Impossibile verificare la casella autorizzata: il token non è stato salvato. '
                    "Riprova con un nuovo /refreshtoken.</p>",
                    status=400,
                )
            if expected_email.endswith("@example.com"):
                return _html_page(
                    "Account Gmail non configurato",
                    '<p class="warn">Configura GMAIL_ACCOUNTS (o GMAIL_EMAIL_&lt;ALIAS&gt;) con l’indirizzo reale: '
                    "il token non è stato salvato.</p>",
                    status=400,
                )
            return _html_page(
                "Casella Gmail non corrispondente",
                f'<p class="warn">Hai autorizzato <b>{html.escape(authorized_email)}</b>, '
                f'non la casella attesa <b>{html.escape(expected_email)}</b>. '
                "Il token non è stato salvato per sicurezza.</p>",
                status=400,
            )
        if expected_email and authorized_email and authorized_email != expected_email:
            verified_html = (
                f'<p class="warn">Attenzione: hai autorizzato <b>{html.escape(authorized_email)}</b>, '
                f'non la casella attesa <b>{html.escape(expected_email)}</b>. '
                "Il token verrà salvato comunque.</p>"
            )
        elif authorized_email:
            verified_html = f'<p class="ok">Casella Gmail verificata: <b>{html.escape(authorized_email)}</b></p>'
        else:
            verified_html = (
                '<p class="warn">Verifica profilo Gmail non disponibile (rete/quota).</p>'
            )

        gh_ok, gh_msg = update_github_actions_secret(env_name, refresh_token)
        client_sync_li = ""
        if gh_ok:
            cs = sync_oauth_client_secrets_to_github(client_id, client_secret)
            cs_ok = bool(cs["client_id"]["ok"] and cs["client_secret"]["ok"])
            cs_cls = "ok" if cs_ok else "warn"
            cs_icon = "✅" if cs_ok else "⚠️"
            cs_msg = "Allineati con Vercel" if cs_ok else f"id={cs['client_id']['detail']}, secret={cs['client_secret']['detail']}"
            client_sync_li = (
                f'<li class="{cs_cls}">{cs_icon} <b>GitHub OAuth Client</b> '
                f'(<code>YT_CLIENT_ID</code> / <code>YT_CLIENT_SECRET</code>): {html.escape(cs_msg)}</li>'
            )
        gh_cls = "ok" if gh_ok else "warn"
        gh_icon = "✅" if gh_ok else "⚠️"
        sync_html = (
            f'<ul><li class="{gh_cls}">{gh_icon} <b>GitHub Actions Secrets</b> '
            f'(<code>{html.escape(env_name)}</code>): {html.escape(str(gh_msg))}</li>{client_sync_li}</ul>'
        )

        if gh_ok:
            fallback_html = (
                '<p class="ok">Sincronizzazione automatica completata su GitHub Actions Secrets: '
                "non è necessario copiare manualmente il token. Puoi chiudere questa pagina.</p>"
            )
        else:
            fallback_html = f"""
            <p class="warn">Fallback manuale: copia questo refresh token nei GitHub Actions Secrets come <code>{html.escape(env_name)}</code>, poi chiudi la pagina.</p>
            <p class="warn">Non incollare il token in chat, issue, log o documenti. Questa pagina lo mostra una sola volta.</p>
            <pre>{html.escape(refresh_token)}</pre>
            """

        corpo_email = f'<p>Casella richiesta: <b>{html.escape(expected_email)}</b></p>' if expected_email else ""
        body = f"""
        {verified_html}
        {corpo_email}
        {sync_html}
        {fallback_html}
        """
        return _html_page("Refresh token Gmail aggiornato", body, status=200)

    # --- RAMO YOUTUBE: verifica canale + sync su GitHub Actions Secrets e Vercel ---
    channel_info = None
    try:
        channel_info = verify_channel_identity(flow.credentials)
    except Exception:
        channel_info = None

    # Lo state è già firmato e legato a target; qui verifichiamo che l'account Google
    # scelto nel consenso sia davvero quello collegato a quel canale, così un errore
    # dell'utente non sovrascrive il refresh token di un altro canale.
    expected_channel = expected_channel_identity(target)
    authorized_id = str((channel_info or {}).get("id") or "").strip()
    expected_id = str((expected_channel or {}).get("id") or "").strip()
    if not authorized_id or not expected_id:
        hint = f"YT_CHANNEL_ID_{target.upper()}"
        return _html_page(
            "Canale YouTube non verificabile",
            f'<p class="warn">Il secret <code>{html.escape(env_name)}</code> <b>NON è stato sovrascritto</b>.</p>'
            f'<p>Imposta <code>{html.escape(hint)}</code> con l’ID del canale atteso'
            f'{f" (canale appena autorizzato: <code>{html.escape(authorized_id)}</code>)" if authorized_id else ""}'
            " e richiedi un nuovo /refreshtoken.</p>",
            status=409,
        )
    if authorized_id != expected_id:
        return _html_page(
            "Canale YouTube errato",
            f'<p class="warn">Hai autorizzato il canale <code>{html.escape(authorized_id)}</code> '
            f'invece di <code>{html.escape(expected_id)}</code>.</p>'
            f'<p>Per sicurezza il secret <code>{html.escape(env_name)}</code> <b>NON è stato sovrascritto</b>. '
            "Apri un nuovo link in incognito e seleziona l'account Google corretto.</p>",
            status=409,
        )

    sync_res = sync_refresh_token_targets(env_name, refresh_token)
    gh_ok = bool(sync_res["github"]["ok"])
    vc_ok = bool(sync_res["vercel"]["ok"])
    if gh_ok:
        sync_oauth_client_secrets_to_github(client_id, client_secret)

    if isinstance(channel_info, dict) and (channel_info.get("title") or channel_info.get("id")):
        verified_html = (
            f'<p class="ok">Canale autorizzato: <b>{html.escape(_mask_channel_title(channel_info.get("title", "")))}</b>'
            f' <span class="muted">(id {html.escape(str(channel_info.get("id") or ""))})</span></p>'
        )
    else:
        verified_html = (
            '<p class="warn">Verifica canale non disponibile (rete/quota). '
            "Controlla di aver scelto l'account Google corretto.</p>"
        )

    gh_cls = "ok" if gh_ok else "warn"
    vc_cls = "ok" if vc_ok else "warn"
    gh_icon = "✅" if gh_ok else "⚠️"
    vc_icon = "✅" if vc_ok else "⚠️"

    sync_html = f"""
    <ul>
      <li class="{gh_cls}">{gh_icon} <b>GitHub Actions Secrets</b> (<code>{html.escape(env_name)}</code>): {html.escape(str(sync_res["github"]["detail"]))}</li>
      <li class="{vc_cls}">{vc_icon} <b>Vercel Environment Variables</b> (<code>{html.escape(env_name)}</code>): {html.escape(str(sync_res["vercel"]["detail"]))}</li>
    </ul>
    """

    if gh_ok and vc_ok:
        fallback_html = (
            '<p class="ok">Sincronizzazione automatica completata su entrambi gli ambienti: '
            "non è necessario copiare manualmente il token. Puoi chiudere questa pagina.</p>"
        )
    else:
        fallback_html = f"""
        <p class="warn">Fallback manuale: copia questo refresh token nei target non aggiornati automaticamente (GitHub Actions Secrets / Vercel) come <code>{html.escape(env_name)}</code>, poi chiudi la pagina.</p>
        <p class="warn">Non incollare il token in chat, issue, log o documenti. Questa pagina lo mostra una sola volta.</p>
        <pre>{html.escape(refresh_token)}</pre>
        """

    body = f"""
    {verified_html}
    <p>Canale richiesto: <b>{html.escape(target)}</b></p>
    {sync_html}
    {fallback_html}
    """
    return _html_page("Refresh token YouTube aggiornato", body, status=200)
