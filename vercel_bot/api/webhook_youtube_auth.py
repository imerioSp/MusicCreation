"""YouTube OAuth refresh-token web flow for Telegram /refreshtoken (IME-6/#111).

Security:
- state is HMAC-signed (YT_OAUTH_STATE_SECRET) with short TTL and channel bound.
- /yt-auth/start and the Telegram command are admin-only; callback validates state.
- Refresh token is shown once in HTML and is NEVER sent to Telegram nor logged.
"""

from __future__ import annotations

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

from flask import Response, request

from api.youtube_auth import (
    ALLOWED_YT_CHANNELS,
    SCOPES,
    build_google_oauth_flow,
    env_name_for_channel_refresh_token,
    is_allowed_channel,
    verify_channel_identity,
)

YT_STATE_TTL_SECONDS = 10 * 60
YT_REDIRECT_URI_DEFAULT = "https://music-creation-psi.vercel.app/yt-auth/callback"
YT_OAUTH_STATE_SECRET_ENV = "YT_OAUTH_STATE_SECRET"


def _wh():
    from api import webhook

    return webhook


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def _get_state_secret() -> str:
    return str(os.environ.get(YT_OAUTH_STATE_SECRET_ENV) or "").strip()


def _get_redirect_uri() -> str:
    return str(os.environ.get("YT_OAUTH_REDIRECT_URI") or YT_REDIRECT_URI_DEFAULT).strip()


def _get_client_creds() -> tuple[str, str]:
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
            # Accept either {web:{...}} / {installed:{...}} or flat dict.
            block = data.get("web") or data.get("installed") or data
            if isinstance(block, dict):
                cid = str(block.get("client_id") or "").strip()
                csec = str(block.get("client_secret") or "").strip()
                if cid and csec:
                    return cid, csec
    return "", ""


def sign_state(channel: str, user_id: str, *, secret: str, now: int | None = None, ttl: int = YT_STATE_TTL_SECONDS, code_verifier: str | None = None) -> str:
    if not secret:
        raise ValueError("Missing state secret")
    ch = str(channel or "").strip().lower()
    if not is_allowed_channel(ch):
        raise ValueError("Invalid channel")
    ts = int(time.time() if now is None else now)
    payload = {
        "c": ch,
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
    ch = str(payload.get("c") or "").strip().lower()
    if not is_allowed_channel(ch):
        raise ValueError("Invalid channel")
    exp = int(payload.get("exp") or 0)
    iat = int(payload.get("iat") or 0)
    ts = int(time.time() if now is None else now)
    if exp <= ts:
        raise ValueError("State expired")
    # Guard against absurd future iat/exp skew.
    if iat > ts + 60:
        raise ValueError("Invalid state time")
    if exp - iat > YT_STATE_TTL_SECONDS + 60:
        raise ValueError("Invalid state ttl")
    payload["c"] = ch
    return payload


def _html_page(title: str, body_html: str, *, status: int = 200) -> Response:
    doc = f"""<!doctype html>
<html lang=\"it\">
<head>
  <meta charset=\"utf-8\" />
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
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
  <div class=\"card\">
    <h1>{html.escape(title)}</h1>
    {body_html}
  </div>
</body>
</html>"""
    return Response(doc, status=status, mimetype="text/html")


def build_start_url(base_url: str, channel: str, state: str) -> str:
    base = str(base_url or "").rstrip("/")
    q = urlencode({"channel": channel, "state": state})
    return f"{base}/yt-auth/start?{q}"


def _external_base_url() -> str:
    # Prefer explicit config; fall back to request host.
    configured = str(os.environ.get("YT_OAUTH_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    # request.url_root includes trailing slash
    root = str(request.url_root or "").strip()
    return root.rstrip("/")


def handle_refreshtoken_command(chat_id: int | str, text: str, user_id: str) -> None:
    wh = _wh()
    parts = str(text or "").strip().split()
    if len(parts) != 2 or not is_allowed_channel(parts[1]):
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "Uso: /refreshtoken <itphonk|spim>\nGenera un link OAuth monouso (solo admin) per rigenerare il refresh token YouTube.",
        })
        return

    channel = parts[1].strip().lower()
    secret = _get_state_secret()
    if not secret:
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "Configurazione mancante: YT_OAUTH_STATE_SECRET non impostato su Vercel.",
        })
        return

    client_id, client_secret = _get_client_creds()
    if not client_id or not client_secret:
        wh.tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "Configurazione mancante: credenziali OAuth YouTube (YT_CLIENT_ID/YT_CLIENT_SECRET) non disponibili.",
        })
        return

    try:
        state = sign_state(channel, str(user_id), secret=secret)
    except Exception:
        wh.tg_post("sendMessage", {"chat_id": chat_id, "text": "Errore generazione link OAuth (state non valido)."})
        return

    base = _external_base_url()
    start_url = build_start_url(base, channel, state)
    env_name = env_name_for_channel_refresh_token(channel)
    wh.tg_post("sendMessage", {
        "chat_id": chat_id,
        "text": (
            f"Rigenerazione refresh token YouTube per <b>{html.escape(channel)}</b>.\n"
            f"1) Apri il link (valido 10 minuti, monouso a livello di state).\n"
            f"2) Completa il consenso Google nel browser.\n"
            f"3) Copia il token mostrato nella pagina e incollalo in Vercel come <code>{html.escape(env_name)}</code>.\n"
            f"4) Chiudi la pagina. Il token non viene inviato in Telegram.\n\n"
            f"<a href=\"{html.escape(start_url, quote=True)}\">Apri consenso Google OAuth</a>"
        ),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    })


def yt_auth_start():
    wh = _wh()
    channel = str(request.args.get("channel") or "").strip().lower()
    state = str(request.args.get("state") or "").strip()
    secret = _get_state_secret()
    if not secret:
        return _html_page("Configurazione mancante", "<p class=\"warn\">YT_OAUTH_STATE_SECRET non configurato.</p>", status=500)

    try:
        payload = verify_state(state, secret=secret)
    except Exception:
        return _html_page("Link non valido", "<p class=\"warn\">State non valido o scaduto. Richiedi un nuovo /refreshtoken da Telegram.</p>", status=400)

    # Admin check: only the configured admin can use the link (uid bound in state) and must be configured.
    state_uid = str(payload.get("u") or "")
    if not wh._is_authorized(state_uid):
        return _html_page("Non autorizzato", "<p class=\"warn\">Utente non autorizzato.</p>", status=403)

    if channel != payload.get("c"):
        return _html_page("Richiesta non valida", "<p class=\"warn\">Canale non coerente con lo state.</p>", status=400)

    client_id, client_secret = _get_client_creds()
    if not client_id or not client_secret:
        return _html_page("Configurazione mancante", "<p class=\"warn\">Credenziali OAuth YouTube mancanti.</p>", status=500)

    redirect_uri = _get_redirect_uri()
    try:
        flow = build_google_oauth_flow(client_id, client_secret, redirect_uri, state=state, scopes=SCOPES)
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        code_verifier = str(getattr(flow, "code_verifier", None) or "").strip()
        if code_verifier:
            # PKCE: persist verifier inside signed state (serverless-safe), then re-bind URL state.
            state_with_cv = sign_state(channel, state_uid, secret=secret, code_verifier=code_verifier)
            auth_url, _ = flow.authorization_url(
                access_type="offline",
                include_granted_scopes="true",
                prompt="consent",
                state=state_with_cv,
            )
    except Exception as e:
        print(f"[yt_auth_start] oauth_flow_error type={type(e).__name__} msg={str(e)[:200]}")
        return _html_page("Errore OAuth", "<p class=\"warn\">Impossibile avviare il flusso OAuth. Controlla la configurazione.</p>", status=500)

    # Redirect to Google consent.
    resp = Response(status=302, mimetype="text/html")
    resp.headers["Location"] = auth_url
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _mask_channel_title(title: str) -> str:
    # Title is not secret, but keep output minimal.
    t = str(title or "").strip()
    return t if t else "(sconosciuto)"


def yt_auth_callback():
    wh = _wh()
    state = str(request.args.get("state") or "").strip()
    secret = _get_state_secret()
    if not secret:
        return _html_page("Configurazione mancante", "<p class=\"warn\">YT_OAUTH_STATE_SECRET non configurato.</p>", status=500)

    try:
        payload = verify_state(state, secret=secret)
    except Exception:
        return _html_page("Link non valido", "<p class=\"warn\">State non valido o scaduto. Richiedi un nuovo /refreshtoken da Telegram.</p>", status=400)

    state_uid = str(payload.get("u") or "")
    if not wh._is_authorized(state_uid):
        return _html_page("Non autorizzato", "<p class=\"warn\">Utente non autorizzato.</p>", status=403)

    channel = str(payload.get("c") or "").strip().lower()
    if not is_allowed_channel(channel):
        return _html_page("Richiesta non valida", "<p class=\"warn\">Canale non valido.</p>", status=400)

    err = str(request.args.get("error") or "").strip()
    if err:
        safe_err = html.escape(err[:80])
        return _html_page(
            "Consenso non completato",
            f"<p class=\"warn\">Google ha restituito un errore: <code>{safe_err}</code>.</p>"
            "<p>Richiedi un nuovo /refreshtoken da Telegram e riprova.</p>",
            status=400,
        )

    code = str(request.args.get("code") or "").strip()
    if not code:
        return _html_page("Richiesta non valida", "<p class=\"warn\">Parametro code mancante.</p>", status=400)

    client_id, client_secret = _get_client_creds()
    if not client_id or not client_secret:
        return _html_page("Configurazione mancante", "<p class=\"warn\">Credenziali OAuth YouTube mancanti.</p>", status=500)

    redirect_uri = _get_redirect_uri()
    authorization_response = request.url
    try:
        # Exchange code -> tokens once. Do NOT log authorization_response, tokens, or code_verifier.
        flow = build_google_oauth_flow(client_id, client_secret, redirect_uri, state=state, scopes=SCOPES)
        code_verifier = str(payload.get("cv") or "").strip()
        if code_verifier:
            flow.code_verifier = code_verifier
        flow.fetch_token(authorization_response=authorization_response)
        refresh_token = ((flow.credentials.refresh_token or "").strip())
        if not refresh_token:
            raise RuntimeError("missing refresh token")
    except Exception as e:
        print(f"[yt_auth_callback] token_exchange_error type={type(e).__name__} msg={str(e)[:200]}")
        return _html_page(
            "Scambio token fallito",
            "<p class=\"warn\">Impossibile completare lo scambio OAuth. Richiedi un nuovo /refreshtoken e riprova.</p>",
            status=400,
        )

    # Verify channel identity (best-effort; uses credentials from the single exchange above).
    channel_info = None
    try:
        channel_info = verify_channel_identity(flow.credentials)
    except Exception:
        # If verification fails (network/quota), still show token but warn.
        channel_info = None

    env_name = env_name_for_channel_refresh_token(channel)
    verified_html = ""
    if isinstance(channel_info, dict) and (channel_info.get("title") or channel_info.get("id")):
        verified_html = (
            f"<p class=\"ok\">Canale autorizzato: <b>{html.escape(_mask_channel_title(channel_info.get('title','')))}</b>"
            f" <span class=\"muted\">(id {html.escape(str(channel_info.get('id') or ''))})</span></p>"
        )
    else:
        verified_html = (
            "<p class=\"warn\">Verifica canale non disponibile (rete/quota). "
            "Controlla di aver scelto l'account Google corretto prima di salvare il token.</p>"
        )

    # Show token once. Never store, never send to Telegram.
    body = f"""
    {verified_html}
    <p>Canale richiesto: <b>{html.escape(channel)}</b></p>
    <p class=\"warn\">Copia subito questo refresh token in Vercel come <code>{html.escape(env_name)}</code>, poi chiudi questa pagina.</p>
    <p class=\"warn\">Non incollare il token in chat, issue, log o documenti. Questa pagina lo mostra una sola volta.</p>
    <pre>{html.escape(refresh_token)}</pre>
    <p class=\"muted\">Dopo aver aggiornato la variabile su Vercel, puoi eliminare eventuali vecchie bozze/token locali.</p>
    """
    return _html_page("Refresh token YouTube generato", body, status=200)
