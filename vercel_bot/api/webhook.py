"""Webhook Flask del bot Vercel: routing delle richieste Telegram e GitHub."""

import base64
import hmac
import html
import json
import os
import time
import requests

from concurrent.futures import ThreadPoolExecutor

from api import webhook_transport as _webhook_transport

# Proxy transport (patchable names kept on api.webhook)
_HTTP_SESSION = _webhook_transport._HTTP_SESSION
_HTTP_ADAPTER = _webhook_transport._HTTP_ADAPTER
_is_mock_fn = _webhook_transport._is_mock_fn
_http_get = _webhook_transport._http_get
_http_post = _webhook_transport._http_post
_http_put = _webhook_transport._http_put

from flask import Flask, Response, redirect, request
from api.opencode_commands import handle_opencode_callback, handle_opencode_reply_message
from api.extra_commands import clear_read_cache, handle_extra_command
from api.scheduled_callbacks import handle_scheduled_callback
from api.genera_wizard import handle_genera_wizard_callback, handle_genera_wizard_reply
from api.smart_links import (
    find_track_by_slug,
    get_cached_public_catalog,
    is_safe_public_music_url,
    render_catalog_page,
    render_track_page,
)
from api.command_usage import (
    build_menu_message,
    get_top_commands,
    get_usage_stats,
    record_command_usage,
    sync_telegram_commands,
)
from api.webhook_utils import (
    gh_get_json_content as _gh_get_json_content_impl,
    is_translation_idea as _is_translation_idea_impl,
    mutate_github_json_with_retry as _mutate_github_json_with_retry_impl,
    resolve_artist_name as _resolve_artist_name_impl,
)

app = Flask(__name__)

from api.webhook_constants import (
    TELEGRAM_TOKEN,
    GITHUB_TOKEN,
    ALLOWED_USER_ID,
    TELEGRAM_WEBHOOK_SECRET,
    GROK_TRANSLATION_WEBHOOK_URL,
    GROK_WEBHOOK_KEY,
    OWNER,
    REPO,
    HISTORY_URL,
    DISPATCH_URL,
    SMART_RELEASE_DISPATCH_URL,
    TRANSLATE_DISPATCH_URL,
    YT_PROPOSALS_URL,
    SOCIAL_PROPOSALS_URL,
    SOCIAL_APPLY_DISPATCH_URL,
    YT_PLAYLIST_PROPOSALS_URL,
    YT_PLAYLIST_APPLY_DISPATCH_URL,
    YT_SCHEDULE_PROPOSALS_URL,
    YT_SCHEDULE_APPLY_DISPATCH_URL,
    YT_APPLY_DISPATCH_URL,
    YT_AUDIT_DISPATCH_URL,
    IDEAS_DISPATCH_URL,
    WEEKLY_PULSE_DISPATCH_URL,
    YT_HISTORY_URL,
    YT_PROMPTS_URL,
    PENDING_MAILS_URL,
    PENDING_REPLIES_URL,
    SEND_REPLY_DISPATCH_URL,
    SEND_MAIL_DISPATCH_URL,
    PENDING_UNSUBS_URL,
    UNSUB_DISPATCH_URL,
    SUBSCRIPTIONS_URL,
    CURATORS_HISTORY_URL,
    DIGEST_DISPATCH_URL,
    MARK_READ_DISPATCH_URL,
    WORKFLOW_RUNS_URL,
)


from api import webhook_auth as _webhook_auth

def _is_authorized(user_id) -> bool:
    """Fail-closed: senza ALLOWED_USER_ID configurato nessuno è autorizzato."""
    return _webhook_auth.is_authorized(user_id, allowed_user_id=ALLOWED_USER_ID)

def _gh_headers():
    return _webhook_auth.gh_headers(github_token=(os.environ.get("GITHUB_TOKEN") or GITHUB_TOKEN))

GH_HEADERS = _gh_headers()


def tg_post(method, payload):
    # wrapper: keeps patchable symbol on api.webhook
    return _webhook_transport.tg_post(method, payload, token=TELEGRAM_TOKEN, http_post=_http_post)


# --- github/state helpers (split step 4, proxy via module) ---
from api import webhook_github_state as _webhook_github_state
from api.webhook_github_state import (
    resolve_artist_name,
    _mutate_history_with_retry,
    update_history_and_get_idea,
    update_quality_rating,
    is_translation_idea,
    trigger_grok_translation,
    trigger_autonomous_translation_workflow,
    trigger_music_workflow,
    _mutate_github_json_with_retry,
    update_pending_mail,
    update_pending_unsub,
    update_subscription_status,
    _normalize_sub_frequency,
    _subscription_monthly_cost,
)

# --- command handlers (split step 5, proxy via module) ---
from api.webhook_commands import (
    handle_spese_command,
    _gh_get_json_content,
    handle_digest_command,
    handle_curators_command,
    handle_status_command,
    handle_ideas_command,
    handle_ytstats_command,
    handle_ytaudit_command,
    handle_pulse_command,
    handle_help_command,
    handle_menu_command,
    handle_syncmenu_command,
    handle_refreshtoken_command,
)

# --- callback handlers (split step 6, proxy via module) ---
from api.webhook_callbacks import (
    handle_callback,
    handle_extra_message,
    _remove_clicked_button_row,
    _handle_pending_quick_callback,
)

def _insecure_webhook_allowed() -> bool:
    """Opt-out esplicito al secret, solo per sviluppo locale.

    Su Vercel (production/preview) il webhook resta sempre fail-closed anche
    se la variabile di opt-out e' impostata per errore nel progetto.
    """
    vercel_env = os.environ.get("VERCEL_ENV", "").strip().lower()
    if vercel_env in ("production", "preview"):
        return False
    flag = (
        os.environ.get("ALLOW_INSECURE_TELEGRAM_WEBHOOK", "").strip()
        or os.environ.get("ALLOW_INSECURE_WEBHOOK", "").strip()
    )
    return flag == "1"


@app.route("/", methods=["GET", "POST"])
@app.route("/api/webhook", methods=["GET", "POST"])
def webhook():
    if request.method == "GET":
        return "Bot webhook attivo!", 200

    if TELEGRAM_WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode("utf-8")
        if not hmac.compare_digest(got, TELEGRAM_WEBHOOK_SECRET.encode("utf-8")):
            return "Forbidden", 403
    elif not _insecure_webhook_allowed():
        # Fail-closed: senza secret il webhook rifiuta sempre. L'unica eccezione
        # e' l'opt-out esplicito per lo sviluppo locale (mai su Vercel prod/preview).
        return "Forbidden", 403

    update = request.get_json(silent=True) or {}
    if "message" in update and handle_opencode_reply_message(update["message"], OWNER, REPO, _gh_headers(), tg_post, ALLOWED_USER_ID):
        return "OK", 200
    if "message" in update and handle_genera_wizard_reply(
        update["message"],
        is_authorized_fn=_is_authorized,
        tg_post=tg_post,
        trigger_music_workflow=trigger_music_workflow,
        trigger_grok_translation=trigger_grok_translation,
        trigger_autonomous_translation_workflow=trigger_autonomous_translation_workflow,
    ):
        return "OK", 200
    if "message" in update and handle_extra_message(update["message"]):
        return "OK", 200
    if "callback_query" in update:
        _cb_raw = update["callback_query"]
        _cb_data = str(_cb_raw.get("data") or "")
        if _cb_data.startswith(("pend_ok:", "pend_ko:", "social_ok:", "social_ko:")):
            _cb_from = str((_cb_raw.get("from") or {}).get("id", ""))
            _cb_id = str(_cb_raw.get("id") or "")
            if not _is_authorized(_cb_from):
                tg_post("answerCallbackQuery", {"callback_query_id": _cb_id, "text": "Non autorizzato."})
                return "OK", 200
            _cb_msg = _cb_raw.get("message") or {}
            _cb_chat = (_cb_msg.get("chat") or {}).get("id")
            _cb_mid = _cb_msg.get("message_id", 0)
            _p_act, _p_rest = _cb_data.split(":", 1)
            if _p_act in ("social_ok", "social_ko"):
                _p_act = "pend_ok" if _p_act == "social_ok" else "pend_ko"
                _p_rest = f"social:{_p_rest}"
            if _handle_pending_quick_callback(_p_act, _p_rest, _cb_chat, _cb_mid, _cb_id, raw_cb_data=_cb_data, orig_msg=_cb_msg):
                return "OK", 200
        handle_callback(update["callback_query"])
    elif "message" in update:
        msg = update["message"]
        uid = str(msg.get("from", {}).get("id", ""))
        text = str(msg.get("text", "")).strip()
        if _is_authorized(uid):
            cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
            chat_id = msg["chat"]["id"]
            tracked_cmd = None
            if cmd == "/spese":
                handle_spese_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/digest":
                handle_digest_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/curators":
                handle_curators_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/status":
                handle_status_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/ideas":
                handle_ideas_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/ytaudit":
                handle_ytaudit_command(chat_id, text)
                tracked_cmd = cmd
            elif cmd == "/ytstats":
                handle_ytstats_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/pulse":
                handle_pulse_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/refreshtoken":
                handle_refreshtoken_command(chat_id, text, uid)
            elif cmd == "/syncmenu":
                handle_syncmenu_command(chat_id)
            elif cmd in ("/menu", "/help", "/start"):
                handle_help_command(chat_id)
            if tracked_cmd:
                record_command_usage(tracked_cmd, OWNER, REPO, _gh_headers(), tg_post_fn=tg_post)
    return "OK", 200


# --- go routes (split step 7) ---
from api import webhook_go_routes as _webhook_go_routes

app.add_url_rule("/go", "smart_links_catalog", _webhook_go_routes.smart_links_catalog, methods=["GET"])
app.add_url_rule("/go/<slug>", "smart_links_track", _webhook_go_routes.smart_links_track, methods=["GET"])

# --- youtube oauth refresh-token routes (IME-6 / #111) ---
from api import webhook_youtube_auth as _webhook_youtube_auth

app.add_url_rule("/yt-auth/start", "yt_auth_start", _webhook_youtube_auth.yt_auth_start, methods=["GET"])
app.add_url_rule("/yt-auth/callback", "yt_auth_callback", _webhook_youtube_auth.yt_auth_callback, methods=["GET"])


# --- internal API for GUI (server-to-server, fail-closed) ---
from api import internal_api as _internal_api
_internal_api.register_internal_routes(app)
