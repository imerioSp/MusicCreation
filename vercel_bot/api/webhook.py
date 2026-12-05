import base64
import hmac
import html
import json
import os
import time
import requests
from concurrent.futures import ThreadPoolExecutor
from requests.adapters import HTTPAdapter

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)


def _is_mock_fn(fn) -> bool:
    mod = str(getattr(fn, "__module__", "") or "")
    return mod.startswith("unittest.mock") or hasattr(fn, "assert_called")


def _http_get(url, **kwargs):
    if _is_mock_fn(requests.get):
        return requests.get(url, **kwargs)
    return _HTTP_SESSION.get(url, **kwargs)


def _http_post(url, **kwargs):
    if _is_mock_fn(requests.post):
        return requests.post(url, **kwargs)
    return _HTTP_SESSION.post(url, **kwargs)


def _http_put(url, **kwargs):
    if _is_mock_fn(requests.put):
        return requests.put(url, **kwargs)
    return _HTTP_SESSION.put(url, **kwargs)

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

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "").strip()
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
GROK_TRANSLATION_WEBHOOK_URL = (
    os.environ.get("GROK_TRANSLATION_WEBHOOK_URL", "").strip()
    or os.environ.get("GROK_WEBHOOK_URL", "").strip()
)
GROK_WEBHOOK_KEY = os.environ.get("GROK_WEBHOOK_KEY", "").strip()

OWNER = "imerioSp"
REPO = "MusicCreation"
HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/history.json"
DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/run_agent.yml/dispatches"
SMART_RELEASE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/smart_release_launch.yml/dispatches"
TRANSLATE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/translate_song_autonomous.yml/dispatches"
YT_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_proposals.json"
SOCIAL_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/social_audit_proposals.json"
SOCIAL_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_social_audit.yml/dispatches"
YT_PLAYLIST_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_playlist_proposals.json"
YT_PLAYLIST_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_playlist.yml/dispatches"
YT_SCHEDULE_PROPOSALS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_schedule_proposals.json"
YT_SCHEDULE_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_schedule.yml/dispatches"
YT_APPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_yt_audit.yml/dispatches"
YT_AUDIT_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/yt_catalog_audit.yml/dispatches"
IDEAS_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/ideas_cron.yml/dispatches"
WEEKLY_PULSE_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/weekly_pulse.yml/dispatches"
YT_HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_history.json"
YT_PROMPTS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/yt_audit_prompts.json"
PENDING_MAILS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_emails.json"
PENDING_REPLIES_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_comment_replies.json"
SEND_REPLY_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_comment_reply.yml/dispatches"
SEND_MAIL_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/send_curator_email.yml/dispatches"
PENDING_UNSUBS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/pending_unsubscribes.json"
UNSUB_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/unsubscribe_service.yml/dispatches"
SUBSCRIPTIONS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/subscriptions.json"
CURATORS_HISTORY_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/curators_history.json"
DIGEST_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/gmail_digest_cron.yml/dispatches"
MARK_READ_DISPATCH_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/mark_gmail_read.yml/dispatches"
WORKFLOW_RUNS_URL = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/runs?per_page=8"


def _is_authorized(user_id) -> bool:
    """Fail-closed: senza ALLOWED_USER_ID configurato nessuno è autorizzato."""
    return bool(ALLOWED_USER_ID) and str(user_id or "") == str(ALLOWED_USER_ID)

def _gh_headers():
    tok = os.environ.get("GITHUB_TOKEN") or GITHUB_TOKEN
    return {
        "Authorization": f"Bearer {tok}",
        "Accept": "application/vnd.github+json",
    }

GH_HEADERS = _gh_headers()


def tg_post(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    r = _http_post(url, json=payload, timeout=10)
    if getattr(r, "status_code", 200) == 400 and isinstance(payload, dict) and payload.get("parse_mode"):
        fb = dict(payload)
        fb.pop("parse_mode", None)
        r = _http_post(url, json=fb, timeout=10)
    return r


def resolve_artist_name(idea):
    return _resolve_artist_name_impl(idea)


def _mutate_history_with_retry(mutator_fn, commit_msg, retries=3):
    """Delega alla helper generica con retry su 409 Conflict."""
    return _mutate_github_json_with_retry(HISTORY_URL, mutator_fn, commit_msg, retries=retries)


def update_history_and_get_idea(idea_id, new_status):
    def _mut(history):
        for item in history:
            if item.get("id") == idea_id:
                prev_status = item.get("status")
                if prev_status == new_status:
                    return (item, True), False  # already_processed=True
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _mutate_history_with_retry(_mut, f"Mark idea {idea_id} as {new_status}")


def update_quality_rating(idea_id, rating):
    def _mut(history):
        for item in reversed(history):
            slug_match = idea_id.lower() in str(item.get("title", "")).lower().replace(" ", "_")
            if item.get("id") == idea_id or slug_match:
                if item.get("quality_rating") == rating:
                    return item, False
                item["quality_rating"] = rating
                return item, True
        return None, False

    return _mutate_history_with_retry(_mut, f"Rate quality {rating} for {idea_id}")


def is_translation_idea(idea):
    return _is_translation_idea_impl(idea)


def trigger_grok_translation(idea):
    if not GROK_TRANSLATION_WEBHOOK_URL:
        return False, "GROK_TRANSLATION_WEBHOOK_URL non configurato su Vercel"

    artist_name = resolve_artist_name(idea)
    payload = {
        "event": "generate_translation",
        "idea_id": str(idea.get("id", "")),
        "title": idea.get("title", ""),
        "artist": artist_name,
        "channel": "spimaiproject",
        "genre": idea.get("genre", ""),
        "market": idea.get("market", ""),
        "summary": idea.get("summary", ""),
        "prompt": idea.get("prompt", ""),
    }
    headers = {"Content-Type": "application/json"}
    if GROK_WEBHOOK_KEY:
        headers["Authorization"] = f"Bearer {GROK_WEBHOOK_KEY}"

    r = _http_post(GROK_TRANSLATION_WEBHOOK_URL, json=payload, headers=headers, timeout=15)
    return 200 <= r.status_code < 300, f"HTTP {r.status_code}"


def trigger_autonomous_translation_workflow(idea):
    artist_name = resolve_artist_name(idea)
    payload = {
        "ref": "main",
        "inputs": {
            "title": str(idea.get("title", "")),
            "prompt": str(idea.get("prompt", "")),
            "genre": str(idea.get("genre", "Pop / Dance")),
            "market": str(idea.get("market", "Italian")),
            "summary": str(idea.get("summary", ""))[:1000],
            "artist_name": artist_name,
            "idea_id": str(idea.get("id", "")),
        },
    }
    r = _http_post(TRANSLATE_DISPATCH_URL, headers=_gh_headers(), json=payload, timeout=10)
    return r.status_code == 204, artist_name


def trigger_music_workflow(idea):
    artist_name = resolve_artist_name(idea)
    payload = {
        "ref": "main",
        "inputs": {
            "prompt": idea["prompt"],
            "genre": idea["genre"],
            "market": idea["market"],
            "artist_name": artist_name,
            "idea_id": str(idea.get("id", "")),
        },
    }
    r = _http_post(DISPATCH_URL, headers=_gh_headers(), json=payload, timeout=10)
    return r.status_code == 204, artist_name



def _mutate_github_json_with_retry(url, mutator_fn, commit_msg, retries=3):
    return _mutate_github_json_with_retry_impl(
        url,
        mutator_fn,
        commit_msg,
        http_get=_http_get,
        http_put=_http_put,
        gh_headers=_gh_headers,
        clear_read_cache=clear_read_cache,
        retries=retries,
    )


def update_pending_mail(mail_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == mail_id:
                if item.get("status") in ("approved", "sent", "discarded"):
                    return (item, True), False
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _mutate_github_json_with_retry(PENDING_MAILS_URL, _mut, f"Mark mail {mail_id} as {new_status}")


def update_pending_unsub(unsub_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == unsub_id:
                if item.get("status") in ("approved", "unsubscribed", "manual_link_sent", "kept"):
                    return (item, True), False
                item["status"] = new_status
                return (item, False), True
        return (None, False), False

    return _mutate_github_json_with_retry(PENDING_UNSUBS_URL, _mut, f"Mark unsubscribe {unsub_id} as {new_status}")


def update_subscription_status(sub_id, new_status):
    def _mut(items):
        for item in items:
            if item.get("id") == sub_id:
                if item.get("status") == new_status and new_status == "cancelled":
                    return (item, True), False
                item["status"] = new_status
                item["updated_at"] = int(time.time())
                return (item, False), True
        return (None, False), False

    return _mutate_github_json_with_retry(SUBSCRIPTIONS_URL, _mut, f"Update subscription {sub_id} -> {new_status}")


def _normalize_sub_frequency(value):
    f = str(value or "").strip().lower()
    if not f:
        return "monthly"
    if any(k in f for k in ("year", "annu", "anno", "12m")):
        return "yearly"
    if any(k in f for k in ("quarter", "trimestr", "3m")):
        return "quarterly"
    if any(k in f for k in ("week", "settiman")):
        return "weekly"
    if any(k in f for k in ("month", "mensil", "mese", "30d")):
        return "monthly"
    return f


def _subscription_monthly_cost(amount, frequency):
    amt = float(amount or 0.0)
    freq = _normalize_sub_frequency(frequency)
    if freq == "yearly":
        return amt / 12.0
    if freq == "quarterly":
        return amt / 3.0
    if freq == "weekly":
        return amt * 4.33
    if freq == "monthly":
        return amt
    return 0.0


def handle_spese_command(chat_id):
    try:
        r = _http_get(SUBSCRIPTIONS_URL, headers=_gh_headers(), timeout=10)
        r.raise_for_status()
        subs = json.loads(base64.b64decode(r.json()["content"]).decode("utf-8"))
        active = [s for s in subs if s.get("status") == "active"]
        if not active:
            tg_post("sendMessage", {"chat_id": chat_id, "text": "💶 Nessun abbonamento attivo registrato in scadenzario."})
            return

        active.sort(key=lambda x: x.get("next_renewal_date") or "9999-12-31")
        tot_m = 0.0
        lines = ["💶 <b>Scadenzario Abbonamenti Attivi</b>\n"]
        unpriced = []
        for s in active:
            amt = float(s.get("amount_eur") or 0.0)
            freq = _normalize_sub_frequency(s.get("frequency", "monthly"))
            delta_v = s.get("last_delta_eur")
            badge = ""
            if isinstance(delta_v, (int, float)) and abs(float(delta_v)) >= 0.5:
                badge = f" {'📈 +' if delta_v > 0 else '📉 '}{float(delta_v):.2f} €"
            if amt <= 0:
                unpriced.append(s)
                continue
            tot_m += _subscription_monthly_cost(amt, freq)
            lines.append(
                f"• <b>{html.escape(s.get('service', ''))}</b> — {amt:.2f} € ({freq}){badge}\n"
                f"  📅 Rinnovo: <code>{html.escape(s.get('next_renewal_date', 'N/D'))}</code> | <code>{html.escape(s.get('account', ''))}</code>"
            )
        if unpriced:
            lines.append("\n⚠️ <b>Da verificare (importo 0 €):</b>")
            for u in unpriced:
                lines.append(f"• {html.escape(u.get('service', ''))} (<code>{html.escape(u.get('next_renewal_date', 'N/D'))}</code>)")
        lines.append(f"\n📊 <b>Totale stimato:</b> ~{tot_m:.2f} €/mese (~{tot_m * 12:.2f} €/anno)")
        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore lettura /spese: {str(e)[:150]}"})


def _gh_get_json_content(url):
    return _gh_get_json_content_impl(url, http_get=_http_get, gh_headers=_gh_headers)


def handle_digest_command(chat_id):
    try:
        r = _http_post(DIGEST_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "📬 <b>Controllo Gmail avviato!</b>\nSto scansionando le 4 caselle su GitHub Actions, riceverai il resoconto tra ~30-60 secondi.",
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /digest (HTTP {r.status_code})."})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /digest: {str(e)[:150]}"})


def handle_curators_command(chat_id):
    try:
        if _is_mock_fn(_gh_get_json_content) or _is_mock_fn(requests.get):
            curators = _gh_get_json_content(CURATORS_HISTORY_URL)
            pending_mails = _gh_get_json_content(PENDING_MAILS_URL)
        else:
            with ThreadPoolExecutor(max_workers=2) as _ex:
                _f1 = _ex.submit(_gh_get_json_content, CURATORS_HISTORY_URL)
                _f2 = _ex.submit(_gh_get_json_content, PENDING_MAILS_URL)
                curators, pending_mails = _f1.result(), _f2.result()

        total = len(curators)
        positives = sum(1 for c in curators if c.get("reply_outcome") in ("positive_added", "needs_assets"))
        negatives = sum(1 for c in curators if c.get("reply_outcome") in ("rejected", "paid_pitch_scam"))
        pending_count = sum(1 for m in pending_mails if m.get("status") == "pending")
        sent_count = sum(1 for m in pending_mails if m.get("status") == "sent")

        lines = [
            "🎧 <b>CRM Curatori Spotify</b>\n",
            f"• <b>Contattati/Proposti:</b> {total} (inviati: {sent_count}, in attesa: {pending_count})",
            f"• <b>Risposte positive/asset:</b> {positives} 🎉",
            f"• <b>Rifiuti / Pay-to-play:</b> {negatives} ⚠️",
        ]

        if curators:
            lines.append("\n<b>Ultimi 5 curatori:</b>")
            outcome_icon = {
                "positive_added": "🎉",
                "needs_assets": "📦",
                "paid_pitch_scam": "⚠️",
                "rejected": "❌",
                "other": "💬",
            }
            for c in reversed(curators[-5:]):
                icon = outcome_icon.get(c.get("reply_outcome", ""), "⏳")
                name = html.escape(str(c.get("curator_name") or c.get("to_email", "")))
                pl = html.escape(str(c.get("playlist_name", "")))
                art = html.escape(str(c.get("artist", "")))
                lines.append(f"{icon} <b>{name}</b> — {pl} <i>({art})</i>")
        else:
            lines.append("\n<i>Nessun curatore ancora registrato.</i>")

        tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /curators: {str(e)[:150]}"})


def handle_status_command(chat_id):
    try:
        r = _http_get(WORKFLOW_RUNS_URL, headers=_gh_headers(), timeout=10)
        r.raise_for_status()
        runs = r.json().get("workflow_runs", [])[:6]
        if not runs:
            tg_post("sendMessage", {"chat_id": chat_id, "text": "⚙️ Nessuna esecuzione recente trovata su GitHub Actions."})
            return

        lines = ["⚙️ <b>Stato Ultimi Workflow GitHub Actions</b>\n"]
        for run in runs:
            status = run.get("status", "")
            concl = run.get("conclusion", "")
            if status != "completed":
                icon = "⏳"
                label = status
            elif concl == "success":
                icon = "✅"
                label = "ok"
            else:
                icon = "❌"
                label = concl or "failed"
            wf_name = html.escape(str(run.get("name", "Workflow")))
            when = html.escape(str(run.get("created_at", ""))[:16].replace("T", " "))
            run_url = html.escape(str(run.get("html_url", "")), quote=True)
            lines.append(f'{icon} <a href="{run_url}">{wf_name}</a> — <code>{when}</code> ({html.escape(label)})')

        tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /status: {str(e)[:150]}"})



def handle_ideas_command(chat_id):
    try:
        r = _http_post(IDEAS_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "💡 <b>Generazione idee avviata!</b>\nSto cercando nuovi trend virali per ItPhonk, spim ai project e Traduzioni su GitHub Actions.",
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /ideas (HTTP {r.status_code})."})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ideas: {str(e)[:150]}"})


def handle_ytstats_command(chat_id):
    try:
        hist = _gh_get_json_content(YT_HISTORY_URL)
        prompts_cfg = _gh_get_json_content(YT_PROMPTS_URL)
        proposals = _gh_get_json_content(YT_PROPOSALS_URL)

        prompt_ver = prompts_cfg.get("version", 1) if isinstance(prompts_cfg, dict) else 1
        evaluated = [h for h in hist if h.get("evaluated")]
        pending_eval = [h for h in hist if not h.get("evaluated")]
        pending_props = sum(1 for pr in proposals if pr.get("status") == "pending")

        deltas = [float(h["delta_vpd_pct"]) for h in evaluated if isinstance(h.get("delta_vpd_pct"), (int, float))]
        avg_delta = (sum(deltas) / len(deltas)) if deltas else None
        avg_txt = f"{avg_delta:+.1f}%" if avg_delta is not None else "N/D"

        lines = [
            "📊 <b>Statistiche YouTube Catalog Audit</b>\n",
            f"• <b>Versione Prompt Audit:</b> v{html.escape(str(prompt_ver))}",
            f"• <b>Proposte in attesa su Telegram:</b> {pending_props}",
            f"• <b>Modifiche applicate:</b> {len(hist)} (valutate 14gg: {len(evaluated)}, in attesa: {len(pending_eval)})",
            f"• <b>Delta medio views/giorno (valutate):</b> <b>{html.escape(avg_txt)}</b>",
        ]

        if evaluated:
            lines.append("\n<b>Ultime valutazioni 14gg:</b>")
            for item in reversed(evaluated[-4:]):
                vid = html.escape(str(item.get("video_id", "")))
                ch = html.escape(str(item.get("channel", "")))
                d_val = item.get("delta_vpd_pct")
                d_str = f"{float(d_val):+.1f}%" if isinstance(d_val, (int, float)) else "N/D"
                lines.append(f"• <code>{vid}</code> ({ch}): <b>{html.escape(d_str)}</b>")

        tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
        })
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ytstats: {str(e)[:150]}"})


def handle_ytaudit_command(chat_id):
    try:
        r = _http_post(YT_AUDIT_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "🎬 <b>Audit Catalogo YouTube avviato!</b>\nSto scansionando spim ai project e ItPhonk, riceverai le proposte su Telegram.",
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /ytaudit (HTTP {r.status_code})."})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ytaudit: {str(e)[:150]}"})


def handle_pulse_command(chat_id):
    try:
        r = _http_post(WEEKLY_PULSE_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "📡 <b>Weekly Creator Pulse avviato!</b>\nSto aggregando metriche YouTube, prompt, CRM curatori e abbonamenti.",
                "parse_mode": "HTML",
            })
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /pulse (HTTP {r.status_code})."})
    except Exception as e:
        tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /pulse: {str(e)[:150]}"})


def handle_help_command(chat_id):
    usage = get_usage_stats(OWNER, REPO, _gh_headers())
    text, markup = build_menu_message(usage)
    tg_post("sendMessage", {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": markup,
        "disable_web_page_preview": True,
    })


def handle_menu_command(chat_id):
    handle_help_command(chat_id)


def handle_syncmenu_command(chat_id):
    usage = get_usage_stats(OWNER, REPO, _gh_headers(), force_refresh=True)
    ok, count = sync_telegram_commands(usage, tg_post)
    top = get_top_commands(usage, limit=5)
    top_txt = ", ".join(f"/{it['cmd']} ({c}×)" for it, c in top) if top else "ordine default (nessun uso registrato ancora)"
    if ok:
        msg = (
            f"🔄 <b>Menu comandi Telegram aggiornato ({count} comandi)!</b>\n"
            f"⭐ <b>In cima:</b> {html.escape(top_txt)}\n"
            f"<i>Se non li vedi subito, chiudi e riapri la chat Telegram.</i>"
        )
    else:
        msg = "❌ Errore aggiornamento menu Telegram (<code>setMyCommands</code>)."
    tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})


def handle_callback(call):
    call_id = call["id"]
    user_id = str(call.get("from", {}).get("id", ""))
    chat_id = call["message"]["chat"]["id"]
    message_id = call["message"]["message_id"]

    if not _is_authorized(user_id):
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Non autorizzato."})
        return

    raw_data = call.get("data", "")
    if ":" not in raw_data:
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione non riconosciuta."})
        return

    action, idea_id = raw_data.split(":", 1)

    if action in ("ytsch_apply", "ytsch_ignore"):
        new_status = "approved" if action == "ytsch_apply" else "ignored"
        try:
            def _mut_sch(proposals):
                for item in proposals:
                    if item.get("id") == idea_id:
                        if item.get("status") != "pending":
                            return (item, True), False
                        item["status"] = new_status
                        return (item, False), True
                return (None, False), False

            sch_item, already = _mutate_github_json_with_retry(
                YT_SCHEDULE_PROPOSALS_URL, _mut_sch, f"YT schedule {action} {idea_id}"
            )
            if not sch_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta programmazione non trovata."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "ytsch_apply":
                disp = _http_post(
                    YT_SCHEDULE_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": idea_id}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Programmazione YouTube avviata!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta programmazione ignorata."})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if handle_opencode_callback(action, idea_id, call_id, chat_id, message_id, OWNER, REPO, _gh_headers(), tg_post):
        return

    if handle_scheduled_callback(action, idea_id, call_id, chat_id, message_id, OWNER, REPO, _gh_headers(), tg_post):
        return

    if handle_genera_wizard_callback(action, idea_id, call_id, chat_id, message_id, tg_post):
        return

    if action == "launch_all":
        try:
            disp = _http_post(
                SMART_RELEASE_DISPATCH_URL,
                headers=_gh_headers(),
                json={"ref": "main", "inputs": {"target_id": str(idea_id)}},
                timeout=10,
            )
            if disp.status_code == 204:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "🚀 Smart Release Launcher avviato!"})
                _remove_clicked_button_row(chat_id, message_id, raw_data, orig_msg=call.get("message"))
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        f"🚀 <b>Smart Release Launcher avviato!</b> (<code>{html.escape(str(idea_id))}</code>)\n"
                        f"Sto programmando in sincronia <b>YT 16:9 + YT Short + Buffer IG/TikTok/Threads</b>."
                    ),
                    "parse_mode": "HTML",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"❌ Errore dispatch (HTTP {disp.status_code})."})
        except Exception as exc:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"❌ Errore: {str(exc)[:140]}"})
        return

    if action == "menu_sync":
        usage = get_usage_stats(OWNER, REPO, _gh_headers(), force_refresh=True)
        ok, count = sync_telegram_commands(usage, tg_post)
        tg_post("answerCallbackQuery", {
            "callback_query_id": call_id,
            "text": f"✅ Menu Telegram aggiornato ({count} comandi)!" if ok else "❌ Errore sync menu.",
        })
        return

    if action == "menu_run":
        target_cmd = f"/{idea_id.lstrip('/').lower()}"
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"▶️ Avvio {target_cmd}..."})
        ctx = {
            "owner": OWNER,
            "repo": REPO,
            "gh_headers": _gh_headers(),
            "tg_post": tg_post,
            "trigger_music_workflow": trigger_music_workflow,
            "trigger_grok_translation": trigger_grok_translation,
        }
        if handle_extra_command(target_cmd, chat_id, ctx):
            record_command_usage(target_cmd, OWNER, REPO, ctx["gh_headers"], tg_post_fn=tg_post)
            return
        direct_map = {
            "/spese": handle_spese_command,
            "/digest": handle_digest_command,
            "/curators": handle_curators_command,
            "/status": handle_status_command,
            "/ideas": handle_ideas_command,
            "/ytaudit": handle_ytaudit_command,
            "/ytstats": handle_ytstats_command,
            "/pulse": handle_pulse_command,
        }
        fn = direct_map.get(target_cmd)
        if fn:
            fn(chat_id)
            record_command_usage(target_cmd, OWNER, REPO, _gh_headers(), tg_post_fn=tg_post)
        else:
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"ℹ️ Usa il comando <code>{html.escape(target_cmd)}</code> in chat.", "parse_mode": "HTML"})
        return

    if action == "gm_read":
        if ":" not in idea_id:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Dati mail non validi."})
            return
        acc_alias, msg_id = idea_id.split(":", 1)
        try:
            r = _http_post(
                MARK_READ_DISPATCH_URL,
                headers=_gh_headers(),
                json={"ref": "main", "inputs": {"account_alias": acc_alias, "message_id": msg_id}},
                timeout=10,
            )
            if r.status_code == 204:
                _remove_clicked_button_row(chat_id, message_id, raw_data, orig_msg=call.get("message"))
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "✅ Segnata come letta su Gmail!"})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore dispatch (HTTP {r.status_code})."})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("ytpl_apply", "ytpl_ignore"):
        new_status = "approved" if action == "ytpl_apply" else "ignored"
        try:
            def _mut_pl(proposals):
                for item in proposals:
                    if item.get("id") == idea_id:
                        if item.get("status") != "pending":
                            return (item, True), False
                        item["status"] = new_status
                        return (item, False), True
                return (None, False), False

            pl_item, already = _mutate_github_json_with_retry(
                YT_PLAYLIST_PROPOSALS_URL, _mut_pl, f"YT playlist {action} {idea_id}"
            )
            if not pl_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta playlist non trovata."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "ytpl_apply":
                disp = _http_post(
                    YT_PLAYLIST_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": idea_id}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Aggiornamento playlist avviato!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta playlist ignorata."})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action.startswith("ytaudit_"):
        mode_map = {
            "ytaudit_all": ("approved_all", "all"),
            "ytaudit_meta": ("approved_meta", "meta"),
            "ytaudit_thumb": ("approved_thumb", "thumb"),
            "ytaudit_ignore": ("ignored", None),
            "ytaudit_reject": ("rejected", None),
            "ytaudit_batch_all": ("approved_batch", "batch_all"),
            "ytaudit_batch_meta": ("approved_batch_meta", "batch_meta"),
            "ytaudit_batch_ignore": ("ignored", None),
            "ytaudit_batch_reject": ("rejected", None),
        }
        if action not in mode_map:
            return
        new_status, dispatch_mode = mode_map[action]
        try:
            def _mut_yt(proposals):
                matched = 0
                for item in proposals:
                    is_match = (
                        item.get("batch_id") == idea_id and item.get("status") == "pending"
                    ) if "batch" in action else (item.get("id") == idea_id and item.get("status") == "pending")
                    if is_match:
                        item["status"] = new_status
                        if new_status in ("rejected", "ignored"):
                            item["preview_thumb_path"] = None
                        matched += 1
                return matched, matched > 0

            matched = _mutate_github_json_with_retry(
                YT_PROPOSALS_URL, _mut_yt, f"YT audit {action} {idea_id}"
            )
            if matched == 0:
                msg_zero = "Riepilogo chiuso (nessuna proposta rimasta)." if action == "ytaudit_batch_ignore" else "Proposta già gestita o non trovata."
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": msg_zero})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if dispatch_mode:
                disp = _http_post(
                    YT_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"target_id": idea_id, "apply_mode": dispatch_mode}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Applicazione avviata ({matched} video)!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                toast = f"Ignorate {matched} proposte (nessun feedback negativo)." if new_status == "ignored" else f"Scartate {matched} proposte."
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": toast})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("sub_keep", "sub_cancel"):
        new_status = "active" if action == "sub_keep" else "cancelled"
        try:
            sub_item, already = update_subscription_status(idea_id, new_status)
            if not sub_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Abbonamento non trovato."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Già archiviato!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            if action == "sub_cancel":
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Abbonamento archiviato!"})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"❌ <b>Abbonamento segnato come disdetto:</b> {html.escape(sub_item.get('service', ''))}",
                    "parse_mode": "HTML",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Rinnovo confermato!"})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"✅ <b>Confermato attivo:</b> {html.escape(sub_item.get('service', ''))}",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("unsub_yes", "unsub_no"):
        new_status = "approved" if action == "unsub_yes" else "kept"
        try:
            u_item, already = update_pending_unsub(idea_id, new_status)
            if not u_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Servizio non trovato."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Scelta già registrata!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            if action == "unsub_yes":
                r = _http_post(UNSUB_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main", "inputs": {"unsub_id": idea_id}}, timeout=10)
                if r.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Disiscrizione avviata!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                    tg_post("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"🚫 <b>Disiscrizione in corso da:</b> {html.escape(u_item.get('sender_name', ''))}",
                        "parse_mode": "HTML",
                    })
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio disiscrizione."})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Servizio mantenuto."})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"✅ <b>Mantenuto attivo:</b> {html.escape(u_item.get('sender_name', ''))} (non te lo riproporrò).",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("reply_send", "reply_trash"):
        new_status = "approved" if action == "reply_send" else "discarded"
        try:
            def _mut_rep(items):
                for item in items:
                    if item.get("id") == idea_id:
                        if item.get("status") in ("approved", "sent", "discarded"):
                            return (item, True), False
                        item["status"] = new_status
                        return (item, False), True
                return (None, False), False

            rep_item, already = _mutate_github_json_with_retry(
                PENDING_REPLIES_URL, _mut_rep, f"Mark comment reply {idea_id} as {new_status}"
            )
            if not rep_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Risposta non trovata."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già eseguita!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "reply_send":
                r = _http_post(
                    SEND_REPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"reply_id": idea_id}},
                    timeout=10,
                )
                if r.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Invio risposta avviato!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio invio risposta."})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Risposta ignorata."})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("mail_send", "mail_trash"):
        new_status = "approved" if action == "mail_send" else "discarded"
        try:
            mail_item, already = update_pending_mail(idea_id, new_status)
            if not mail_item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Email non trovata."})
                return
            if already:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già eseguita!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            if action == "mail_send":
                r = _http_post(SEND_MAIL_DISPATCH_URL, headers=_gh_headers(), json={"ref": "main", "inputs": {"mail_id": idea_id}}, timeout=10)
                if r.status_code == 204:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Invio avviato!"})
                    tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                    tg_post("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"📤 <b>Invio in corso</b> da <code>{html.escape(mail_item['sender_account'])}</code> a <code>{html.escape(mail_item['to_email'])}</code>...",
                        "parse_mode": "HTML",
                    })
                else:
                    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio invio."})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Email cestinata."})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"🗑️ <b>Cestinata proposta per:</b> {html.escape(mail_item['curator_name'])}",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action == "drvpub":
        sub = idea_id.split(":", 1)
        prop_id = sub[0]
        apply_mode = sub[1] if len(sub) > 1 else "all"
        wf_url = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_drive_social.yml/dispatches"
        try:
            r = requests.post(
                wf_url,
                headers=_gh_headers(),
                json={"ref": "main", "inputs": {"target_id": prop_id, "apply_mode": apply_mode}},
                timeout=10,
            )
            if r.status_code == 204:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Avviata azione ({apply_mode})!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore dispatch HTTP {r.status_code}"})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:120]}"})
        return

    if action in ("rate_top", "rate_low"):
        rating = "top" if action == "rate_top" else "low"
        try:
            item = update_quality_rating(idea_id, rating)
            if not item:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Brano non trovato in history.json."})
                return
            label = "🔥 Audio/Cover Top" if rating == "top" else "👎 Qualità bassa"
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Feedback salvato: {label}"})
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action not in ("approve", "approve_grok", "approve_auto", "reject"):
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione non supportata."})
        return

    new_status = "approved" if action in ("approve", "approve_grok", "approve_auto") else "rejected"

    try:
        idea, already_done = update_history_and_get_idea(idea_id, new_status)
        if not idea:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea non trovata in history.json."})
            return

        if already_done:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già registrata!"})
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            return

        safe_title = html.escape(str(idea["title"]))
        if action == "approve_auto":
            ok, artist_name = trigger_autonomous_translation_workflow(idea)
            if ok:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Creazione autonoma avviata!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        "⚡ <b>Creazione autonoma traduzione avviata:</b> " + safe_title
                        + "\n🎤 <b>Canale:</b> " + html.escape(artist_name)
                        + " | 🌍 <b>Lingua:</b> " + html.escape(str(idea.get("market", "Italian")))
                    ),
                    "parse_mode": "HTML",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio workflow traduzione autonoma."})
        elif action == "approve_grok" or (action == "approve" and is_translation_idea(idea)):
            ok, detail = trigger_grok_translation(idea)
            if ok:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Traduzione inviata a Grok Bot!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🤖 <b>Traduzione delegata a Grok Bot:</b> " + safe_title + "\n🌍 <b>Mercato:</b> " + html.escape(str(idea.get("market", ""))),
                    "parse_mode": "HTML",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore Grok Bot: {detail}"})
        elif action == "approve":
            ok, artist_name = trigger_music_workflow(idea)
            if ok:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Workflow avviato!"})
                tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🚀 <b>Avviata generazione per:</b> " + safe_title + "\n🎤 <b>Canale:</b> " + html.escape(artist_name),
                    "parse_mode": "HTML",
                })
            else:
                tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio GitHub Actions."})
        else:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea scartata e salvata in memoria."})
            tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "🗑️ <b>Scartata:</b> " + safe_title,
                "parse_mode": "HTML",
            })
    except Exception as e:
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})



def handle_extra_message(msg):
    user_id = str(msg.get("from", {}).get("id", ""))
    if not _is_authorized(user_id):
        return False
    text = str(msg.get("text") or "").strip()
    low = text.lower()
    if not (text.startswith("/") or low.startswith(("ok ", "ko ")) or low in ("ok", "ko")):
        return False
    chat_id = msg["chat"]["id"]
    ctx = {
        "owner": OWNER,
        "repo": REPO,
        "gh_headers": _gh_headers(),
        "tg_post": tg_post,
        "trigger_music_workflow": trigger_music_workflow,
        "trigger_grok_translation": trigger_grok_translation,
    }
    handled = handle_extra_command(text, chat_id, ctx)
    if handled:
        record_command_usage(text, OWNER, REPO, ctx["gh_headers"], tg_post_fn=tg_post)
    return handled

def _remove_clicked_button_row(chat_id: int, message_id: int, raw_cb_data: str, orig_msg: dict | None = None):
    """Rimuove solo la riga cliccata dalla tastiera (o tutta la tastiera se non restano bottoni)."""
    if not chat_id or not message_id:
        return
    remaining_rows = []
    if isinstance(orig_msg, dict):
        orig_kb = (orig_msg.get("reply_markup") or {}).get("inline_keyboard") or []
        for row in orig_kb:
            if not any(str(btn.get("callback_data") or "") == raw_cb_data for btn in row):
                remaining_rows.append(row)
    tg_post("editMessageReplyMarkup", {
        "chat_id": chat_id,
        "message_id": message_id,
        "reply_markup": {"inline_keyboard": remaining_rows},
    })


def _handle_pending_quick_callback(action: str, data_payload: str, chat_id: int, message_id: int, cb_id: str, raw_cb_data: str = "", orig_msg: dict | None = None) -> bool:
    if action not in ("pend_ok", "pend_ko"):
        return False
    parts = str(data_payload or "").split(":", 1)
    if len(parts) != 2:
        tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "ID non valido"})
        tg_post("sendMessage", {"chat_id": chat_id, "text": "⚠️ Formato callback pend_ok/pend_ko non valido."})
        return True

    kind, item_id = parts[0].strip(), parts[1].strip()
    is_ok = action == "pend_ok"

    try:
        if kind == "yt":
            new_st = "approved_all" if is_ok else "rejected"
            def _mut_yt(items):
                for it in items:
                    if isinstance(it, dict) and str(it.get("id") or "") == item_id:
                        if str(it.get("status") or "pending") != "pending":
                            return (it, True), False
                        it["status"] = new_st
                        if not is_ok:
                            it["preview_thumb_path"] = None
                        return (it, False), True
                return (None, False), False
            res_it, already = _mutate_github_json_with_retry(YT_PROPOSALS_URL, _mut_yt, f"Pending {action} yt {item_id}")
            if not res_it:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta YT non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta YT <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta YT Audit già elaborata."
            elif is_ok:
                r = _http_post(
                    YT_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"target_id": item_id, "apply_mode": "all"}},
                    timeout=10,
                )
                status_txt = "✅ OK: proposta YT Audit approvata e workflow avviato." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta YT Audit cancellata/scartata (rejected)."

        elif kind == "idea":
            new_st = "approved" if is_ok else "rejected"
            idea_obj, already = update_history_and_get_idea(item_id, new_st)
            if not idea_obj:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Idea non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Idea <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if is_ok and not already:
                if is_translation_idea(idea_obj):
                    ok_g, det_g = trigger_grok_translation(idea_obj)
                    status_txt = f"✅ OK: idea approvata e inviata a Grok ({det_g}, ok={ok_g})."
                else:
                    ok_m, art_m = trigger_music_workflow(idea_obj)
                    status_txt = f"✅ OK: idea approvata e avviata ({art_m})." if ok_m else "✅ OK salvato (errore workflow)."
            else:
                status_txt = "🗑️ KO: idea scartata (rejected)." if not is_ok else "ℹ️ Già elaborata."

        elif kind == "unsub":
            new_st = "approved" if is_ok else "kept"
            u_obj, already = update_pending_unsub(item_id, new_st)
            if not u_obj:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Disiscrizione non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Disiscrizione <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if is_ok and not already:
                r = _http_post(
                    UNSUB_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"unsub_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: disiscrizione avviata." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: disiscrizione scartata (servizio mantenuto)." if not is_ok else "ℹ️ Già gestita."

        elif kind == "sch":
            new_st = "approved" if is_ok else "ignored"
            def _mut_sch(items):
                for it in items:
                    if isinstance(it, dict) and str(it.get("id") or "") == item_id:
                        if str(it.get("status") or "pending") != "pending":
                            return (it, True), False
                        it["status"] = new_st
                        return (it, False), True
                return (None, False), False
            res_sch, already = _mutate_github_json_with_retry(YT_SCHEDULE_PROPOSALS_URL, _mut_sch, f"Pending {action} sch {item_id}")
            if not res_sch:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta programmazione non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta programmazione <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta programmazione già elaborata."
            elif is_ok:
                r = _http_post(
                    YT_SCHEDULE_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: programmazione video privati approvata e in applicazione." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta programmazione scartata (ignored)."

        elif kind == "pl":
            new_st = "approved" if is_ok else "ignored"
            def _mut_pl(items):
                for it in items:
                    if isinstance(it, dict) and str(it.get("id") or "") == item_id:
                        if str(it.get("status") or "pending") != "pending":
                            return (it, True), False
                        it["status"] = new_st
                        return (it, False), True
                return (None, False), False
            res_pl, already = _mutate_github_json_with_retry(YT_PLAYLIST_PROPOSALS_URL, _mut_pl, f"Pending {action} pl {item_id}")
            if not res_pl:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta playlist non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta playlist <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta playlist già elaborata."
            elif is_ok:
                r = _http_post(
                    YT_PLAYLIST_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: proposta playlist approvata e in applicazione." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta playlist scartata (ignored)."

        elif kind == "social":
            new_st = "approved" if is_ok else "rejected"
            def _mut_soc(items):
                for it in items:
                    if isinstance(it, dict) and str(it.get("id") or "") == item_id:
                        if str(it.get("status") or "pending") != "pending":
                            return (it, True), False
                        it["status"] = new_st
                        return (it, False), True
                return (None, False), False
            res_soc, already = _mutate_github_json_with_retry(SOCIAL_PROPOSALS_URL, _mut_soc, f"Social {action} {item_id}")
            if not res_soc:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta social non trovata"})
                return True
            if already:
                status_txt = "ℹ️ Proposta Social Audit già elaborata."
            elif is_ok:
                r = _http_post(
                    SOCIAL_APPLY_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: proposta Social Audit approvata e in applicazione." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta Social Audit scartata (rejected)."

        elif kind == "mail":
            new_st = "approved" if is_ok else "discarded"
            m_obj, already = update_pending_mail(item_id, new_st)
            if not m_obj:
                tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Email non trovata"})
                tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Email <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Email già gestita in precedenza."
            elif is_ok:
                r = _http_post(
                    SEND_MAIL_DISPATCH_URL,
                    headers=_gh_headers(),
                    json={"ref": "main", "inputs": {"mail_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: invio email curatore avviato." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: email cancellata/scartata (discarded)."

        else:
            tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Tipo non supportato"})
            tg_post("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Tipo proposta <code>{html.escape(kind)}</code> non supportato.", "parse_mode": "HTML"})
            return True

        _remove_clicked_button_row(chat_id, message_id, raw_cb_data or f"{action}:{data_payload}", orig_msg)
        tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": status_txt[:180]})
        tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": f"{status_txt}\nID: <code>{html.escape(item_id)}</code>",
            "parse_mode": "HTML",
        })
        return True
    except Exception as exc:
        tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Errore KO/OK"})
        tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": f"❌ Errore su <code>{html.escape(item_id)}</code>: <code>{html.escape(str(exc)[:180])}</code>",
            "parse_mode": "HTML",
        })
        return True


@app.route("/", methods=["GET", "POST"])
@app.route("/api/webhook", methods=["GET", "POST"])
def webhook():
    if request.method == "GET":
        return "Bot webhook attivo!", 200

    vercel_env = str(os.environ.get("VERCEL_ENV", "")).strip().lower()
    is_prod = vercel_env == "production"
    is_preview = vercel_env == "preview"
    if TELEGRAM_WEBHOOK_SECRET:
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode("utf-8")
        if not hmac.compare_digest(got, TELEGRAM_WEBHOOK_SECRET.encode("utf-8")):
            return "Forbidden", 403
    elif is_prod or is_preview:
        # Fail-closed su ambienti Vercel (prod/preview): il secret ? obbligatorio.
        return "Forbidden", 403
    elif os.environ.get("ALLOW_INSECURE_TELEGRAM_WEBHOOK", "").strip() != "1":
        # Dev locale: consenti solo se esplicitamente abilitato.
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
                handle_ytaudit_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/ytstats":
                handle_ytstats_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/pulse":
                handle_pulse_command(chat_id)
                tracked_cmd = cmd
            elif cmd == "/syncmenu":
                handle_syncmenu_command(chat_id)
            elif cmd in ("/menu", "/help", "/start"):
                handle_help_command(chat_id)
            if tracked_cmd:
                record_command_usage(tracked_cmd, OWNER, REPO, _gh_headers(), tg_post_fn=tg_post)
    return "OK", 200


@app.route("/go", methods=["GET"])
def smart_links_catalog():
    tracks = get_cached_public_catalog(lambda: _gh_get_json_content(HISTORY_URL))
    return Response(render_catalog_page(tracks), status=200, mimetype="text/html")


@app.route("/go/<slug>", methods=["GET"])
def smart_links_track(slug):
    tracks = get_cached_public_catalog(lambda: _gh_get_json_content(HISTORY_URL))
    track = find_track_by_slug(tracks, slug)
    if not track:
        return Response(render_catalog_page(tracks), status=404, mimetype="text/html")
    dest = str(request.args.get("to") or "").strip().lower()
    if dest == "spotify" and is_safe_public_music_url(track.get("spotify_url", "")):
        return redirect(track["spotify_url"], code=302)
    if dest == "youtube" and is_safe_public_music_url(track.get("youtube_url", "")):
        return redirect(track["youtube_url"], code=302)
    return Response(render_track_page(track), status=200, mimetype="text/html")
