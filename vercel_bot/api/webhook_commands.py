"""Command handlers for webhook (split step 5)."""
import base64
import html
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from api.command_usage import (
    build_menu_message,
    get_top_commands,
    get_usage_stats,
    sync_telegram_commands,
)
from api.webhook_constants import *
from api.webhook_utils import (
    gh_get_json_content as _gh_get_json_content_impl,
    is_translation_idea as _is_translation_idea_impl,
    mutate_github_json_with_retry as _mutate_github_json_with_retry_impl,
    resolve_artist_name as _resolve_artist_name_impl,
)
from api.webhook_github_state import _normalize_sub_frequency, _subscription_monthly_cost
from api.webhook_transport import _is_mock_fn

def _wh():
    from api import webhook
    return webhook

def handle_spese_command(chat_id):
    try:
        r = _wh()._http_get(_wh().SUBSCRIPTIONS_URL, headers=_wh()._gh_headers(), timeout=10)
        r.raise_for_status()
        subs = json.loads(base64.b64decode(r.json()["content"]).decode("utf-8"))
        active = [s for s in subs if s.get("status") == "active"]
        if not active:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": "💶 Nessun abbonamento attivo registrato in scadenzario."})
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
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore lettura /spese: {str(e)[:150]}"})


def _gh_get_json_content(url):
    return _gh_get_json_content_impl(url, http_get=_wh()._http_get, gh_headers=_wh()._gh_headers)


def handle_digest_command(chat_id):
    try:
        r = _wh()._http_post(_wh().DIGEST_DISPATCH_URL, headers=_wh()._gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            _wh().tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "📬 <b>Controllo Gmail avviato!</b>\nSto scansionando le 4 caselle su GitHub Actions, riceverai il resoconto tra ~30-60 secondi.",
                "parse_mode": "HTML",
            })
        else:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /digest (HTTP {r.status_code})."})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /digest: {str(e)[:150]}"})


def handle_curators_command(chat_id):
    try:
        if _is_mock_fn(_wh()._gh_get_json_content) or _is_mock_fn(requests.get):
            curators = _wh()._gh_get_json_content(_wh().CURATORS_HISTORY_URL)
            pending_mails = _wh()._gh_get_json_content(_wh().PENDING_MAILS_URL)
        else:
            with ThreadPoolExecutor(max_workers=2) as _ex:
                _f1 = _ex.submit(_wh()._gh_get_json_content, _wh().CURATORS_HISTORY_URL)
                _f2 = _ex.submit(_wh()._gh_get_json_content, _wh().PENDING_MAILS_URL)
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

        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /curators: {str(e)[:150]}"})


def handle_status_command(chat_id):
    try:
        r = _wh()._http_get(_wh().WORKFLOW_RUNS_URL, headers=_wh()._gh_headers(), timeout=10)
        r.raise_for_status()
        runs = r.json().get("workflow_runs", [])[:6]
        if not runs:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": "⚙️ Nessuna esecuzione recente trovata su GitHub Actions."})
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

        _wh().tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /status: {str(e)[:150]}"})



def handle_ideas_command(chat_id):
    try:
        r = _wh()._http_post(_wh().IDEAS_DISPATCH_URL, headers=_wh()._gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            _wh().tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "💡 <b>Generazione idee avviata!</b>\nSto cercando nuovi trend virali per ItPhonk, spim ai project e Traduzioni su GitHub Actions.",
                "parse_mode": "HTML",
            })
        else:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /ideas (HTTP {r.status_code})."})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ideas: {str(e)[:150]}"})


def handle_ytstats_command(chat_id):
    try:
        hist = _wh()._gh_get_json_content(YT_HISTORY_URL)
        prompts_cfg = _wh()._gh_get_json_content(YT_PROMPTS_URL)
        proposals = _wh()._gh_get_json_content(YT_PROPOSALS_URL)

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

        _wh().tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
        })
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ytstats: {str(e)[:150]}"})


def handle_ytaudit_command(chat_id, text=""):
    try:
        is_full = any(a.lower() == "full" for a in str(text or "").split()[1:])
        payload = {"ref": "main"}
        if is_full:
            payload["inputs"] = {"mode": "full"}
        r = _wh()._http_post(_wh().YT_AUDIT_DISPATCH_URL, headers=_wh()._gh_headers(), json=payload, timeout=10)
        if r.status_code == 204:
            msg = (
                "🔎 <b>Audit completo di conformità YouTube avviato!</b>\n"
                "Controllo TUTTI i video di spim ai project e ItPhonk (titolo, descrizione, tag, copertina, stato) "
                "e riceverai su Telegram solo le proposte per i video con violazioni."
                if is_full else
                "🎬 <b>Audit Catalogo YouTube avviato!</b>\n"
                "Sto scansionando spim ai project e ItPhonk, riceverai le proposte su Telegram."
            )
            _wh().tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": msg,
                "parse_mode": "HTML",
            })
        else:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /ytaudit (HTTP {r.status_code})."})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /ytaudit: {str(e)[:150]}"})


def handle_pulse_command(chat_id):
    try:
        r = _wh()._http_post(_wh().WEEKLY_PULSE_DISPATCH_URL, headers=_wh()._gh_headers(), json={"ref": "main"}, timeout=10)
        if r.status_code == 204:
            _wh().tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "📡 <b>Weekly Creator Pulse avviato!</b>\nSto aggregando metriche YouTube, prompt, CRM curatori e abbonamenti.",
                "parse_mode": "HTML",
            })
        else:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore avvio /pulse (HTTP {r.status_code})."})
    except Exception as e:
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❌ Errore /pulse: {str(e)[:150]}"})


def handle_help_command(chat_id):
    usage = get_usage_stats(OWNER, REPO, _wh()._gh_headers())
    text, markup = build_menu_message(usage)
    _wh().tg_post("sendMessage", {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "reply_markup": markup,
        "disable_web_page_preview": True,
    })


def handle_menu_command(chat_id):
    _wh().handle_help_command(chat_id)


def handle_syncmenu_command(chat_id):
    usage = get_usage_stats(OWNER, REPO, _wh()._gh_headers(), force_refresh=True)
    ok, count = sync_telegram_commands(usage, _wh().tg_post)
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
    _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": msg, "parse_mode": "HTML"})

def handle_refreshtoken_command(chat_id, text, user_id):
    from api.webhook_youtube_auth import handle_refreshtoken_command as _impl
    return _impl(chat_id, text, user_id)
