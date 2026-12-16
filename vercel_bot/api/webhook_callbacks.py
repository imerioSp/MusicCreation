"""Callback handlers for webhook (split step 6)."""
import base64
import hmac
import html
import json
import os
import time
from datetime import datetime, timezone

import requests

from api.webhook_constants import *
from api.opencode_commands import handle_opencode_callback, handle_opencode_reply_message
from api.extra_commands import clear_read_cache, handle_extra_command
from api.scheduled_callbacks import handle_scheduled_callback
from api.genera_wizard import handle_genera_wizard_callback, handle_genera_wizard_reply
from api.command_usage import (
    build_menu_message,
    get_top_commands,
    get_usage_stats,
    record_command_usage,
    sync_telegram_commands,
)

def _wh():
    from api import webhook
    return webhook

def _ytaudit_markup(p: dict) -> list[list[dict]]:
    """Tastiera standard della card audit (usata per ripristinarla dopo un annulla)."""
    pid = p.get("id")
    rows = [[
        {"text": "✅ Approva tutto", "callback_data": f"ytaudit_all:{pid}"},
        {"text": "📝 Solo SEO e Config", "callback_data": f"ytaudit_meta:{pid}"},
    ]]
    second_row = []
    if p.get("preview_thumb_path"):
        second_row.append({"text": "🖼️ Solo cover", "callback_data": f"ytaudit_thumb:{pid}"})
    second_row += [
        {"text": "⏭️ Ignora", "callback_data": f"ytaudit_ignore:{pid}"},
        {"text": "❌ Rifiuta", "callback_data": f"ytaudit_reject:{pid}"},
    ]
    rows.append(second_row)
    if str(p.get("action") or "").strip().lower() == "delete":
        rows.append([{"text": "🗑️ Elimina (doppia conferma)", "callback_data": f"ytaudit_delete:{pid}"}])
    return rows


def handle_ytaudit_delete_callback(action, idea_id, call_id, chat_id, message_id) -> None:
    """Doppia conferma per l'eliminazione: la prima pressione non modifica nulla."""
    try:
        proposals = _wh()._gh_get_json_content(_wh().YT_PROPOSALS_URL) or []
        target = next(
            (x for x in proposals if isinstance(x, dict) and str(x.get("id") or "") == str(idea_id)),
            None,
        )
        if not target:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta non trovata."})
            return
        if str(target.get("action") or "").strip().lower() != "delete":
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Questa proposta non prevede eliminazione."})
            return

        if action == "ytaudit_delete":
            if str(target.get("status") or "") != "pending":
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita."})
                return
            _wh().tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": [[
                    {"text": "⚠️ Confermo eliminazione", "callback_data": f"ytaudit_delete_confirm:{idea_id}"},
                    {"text": "↩️ Annulla", "callback_data": f"ytaudit_delete_cancel:{idea_id}"},
                ]]},
            })
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Seconda conferma richiesta."})
            return

        if action == "ytaudit_delete_cancel":
            _wh().tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": _ytaudit_markup(target)},
            })
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Eliminazione annullata."})
            return

        def _mut_del(items):
            for item in items:
                if str(item.get("id") or "") == str(idea_id):
                    if str(item.get("status") or "") != "pending" or str(item.get("action") or "").strip().lower() != "delete":
                        return (item, True), False
                    item["status"] = "approved_delete"
                    item["delete_confirmed_at"] = datetime.now(timezone.utc).isoformat()
                    return (item, False), True
            return (None, False), False

        item, already = _wh()._mutate_github_json_with_retry(
            _wh().YT_PROPOSALS_URL, _mut_del, f"YT audit delete confirm {idea_id}"
        )
        if not item:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta non trovata."})
            return
        if already:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita."})
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            return

        disp = _wh()._http_post(
            _wh().YT_APPLY_DISPATCH_URL,
            headers=_wh()._gh_headers(),
            json={"ref": "main", "inputs": {"target_id": idea_id, "apply_mode": "delete"}},
            timeout=10,
        )
        if disp.status_code == 204:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Eliminazione avviata!"})
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        else:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
    except Exception as e:
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})


def handle_callback(call):
    call_id = call["id"]
    user_id = str(call.get("from", {}).get("id", ""))
    chat_id = call["message"]["chat"]["id"]
    message_id = call["message"]["message_id"]

    if not _wh()._is_authorized(user_id):
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Non autorizzato."})
        return

    raw_data = call.get("data", "")
    if ":" not in raw_data:
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione non riconosciuta."})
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

            sch_item, already = _wh()._mutate_github_json_with_retry(
                _wh().YT_SCHEDULE_PROPOSALS_URL, _mut_sch, f"YT schedule {action} {idea_id}"
            )
            if not sch_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta programmazione non trovata."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "ytsch_apply":
                disp = _wh()._http_post(
                    _wh().YT_SCHEDULE_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": idea_id}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Programmazione YouTube avviata!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta programmazione ignorata."})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if handle_opencode_callback(action, idea_id, call_id, chat_id, message_id, OWNER, REPO, _wh()._gh_headers(), _wh().tg_post):
        return

    if handle_scheduled_callback(action, idea_id, call_id, chat_id, message_id, OWNER, REPO, _wh()._gh_headers(), _wh().tg_post):
        return

    if handle_genera_wizard_callback(action, idea_id, call_id, chat_id, message_id, _wh().tg_post):
        return

    if action == "launch_all":
        try:
            disp = _wh()._http_post(
                _wh().SMART_RELEASE_DISPATCH_URL,
                headers=_wh()._gh_headers(),
                json={"ref": "main", "inputs": {"target_id": str(idea_id)}},
                timeout=10,
            )
            if disp.status_code == 204:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "🚀 Smart Release Launcher avviato!"})
                _wh()._remove_clicked_button_row(chat_id, message_id, raw_data, orig_msg=call.get("message"))
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        f"🚀 <b>Smart Release Launcher avviato!</b> (<code>{html.escape(str(idea_id))}</code>)\n"
                        f"Sto programmando in sincronia <b>YT 16:9 + YT Short + Buffer IG/TikTok/Threads</b>."
                    ),
                    "parse_mode": "HTML",
                })
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"❌ Errore dispatch (HTTP {disp.status_code})."})
        except Exception as exc:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"❌ Errore: {str(exc)[:140]}"})
        return

    if action == "menu_sync":
        usage = _wh().get_usage_stats(OWNER, REPO, _wh()._gh_headers(), force_refresh=True)
        ok, count = _wh().sync_telegram_commands(usage, _wh().tg_post)
        _wh().tg_post("answerCallbackQuery", {
            "callback_query_id": call_id,
            "text": f"✅ Menu Telegram aggiornato ({count} comandi)!" if ok else "❌ Errore sync menu.",
        })
        return

    if action == "menu_run":
        target_cmd = f"/{idea_id.lstrip('/').lower()}"
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"▶️ Avvio {target_cmd}..."})
        ctx = {
            "owner": OWNER,
            "repo": REPO,
            "gh_headers": _wh()._gh_headers(),
            "tg_post": _wh().tg_post,
            "trigger_music_workflow": _wh().trigger_music_workflow,
            "trigger_grok_translation": _wh().trigger_grok_translation,
        }
        if handle_extra_command(target_cmd, chat_id, ctx):
            _wh().record_command_usage(target_cmd, OWNER, REPO, ctx["gh_headers"], tg_post_fn=_wh().tg_post)
            return
        direct_map = {
            "/spese": _wh().handle_spese_command,
            "/digest": _wh().handle_digest_command,
            "/curators": _wh().handle_curators_command,
            "/status": _wh().handle_status_command,
            "/ideas": _wh().handle_ideas_command,
            "/ytaudit": _wh().handle_ytaudit_command,
            "/ytstats": _wh().handle_ytstats_command,
            "/pulse": _wh().handle_pulse_command,
        }
        fn = direct_map.get(target_cmd)
        if fn:
            fn(chat_id)
            _wh().record_command_usage(target_cmd, OWNER, REPO, _wh()._gh_headers(), tg_post_fn=_wh().tg_post)
        else:
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"ℹ️ Usa il comando <code>{html.escape(target_cmd)}</code> in chat.", "parse_mode": "HTML"})
        return

    if action == "gm_read":
        if ":" not in idea_id:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Dati mail non validi."})
            return
        acc_alias, msg_id = idea_id.split(":", 1)
        try:
            r = _wh()._http_post(
                _wh().MARK_READ_DISPATCH_URL,
                headers=_wh()._gh_headers(),
                json={"ref": "main", "inputs": {"account_alias": acc_alias, "message_id": msg_id}},
                timeout=10,
            )
            if r.status_code == 204:
                _wh()._remove_clicked_button_row(chat_id, message_id, raw_data, orig_msg=call.get("message"))
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "✅ Segnata come letta su Gmail!"})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore dispatch (HTTP {r.status_code})."})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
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

            pl_item, already = _wh()._mutate_github_json_with_retry(
                _wh().YT_PLAYLIST_PROPOSALS_URL, _mut_pl, f"YT playlist {action} {idea_id}"
            )
            if not pl_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta playlist non trovata."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta già gestita!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "ytpl_apply":
                disp = _wh()._http_post(
                    _wh().YT_PLAYLIST_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": idea_id}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Aggiornamento playlist avviato!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Proposta playlist ignorata."})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("ytaudit_delete", "ytaudit_delete_confirm", "ytaudit_delete_cancel"):
        handle_ytaudit_delete_callback(action, idea_id, call_id, chat_id, message_id)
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
                    if "batch" in action:
                        # Le proposte nate per l'eliminazione seguono solo il flusso delete dedicato.
                        is_match = (
                            item.get("batch_id") == idea_id
                            and item.get("status") == "pending"
                            and item.get("action") != "delete"
                        )
                    else:
                        # Come nei rami batch, le proposte delete seguono solo il flusso dedicato.
                        is_match = (
                            item.get("id") == idea_id
                            and item.get("status") == "pending"
                            and item.get("action") != "delete"
                        )
                    if is_match:
                        item["status"] = new_status
                        if new_status in ("rejected", "ignored"):
                            item["preview_thumb_path"] = None
                        matched += 1
                return matched, matched > 0

            matched = _wh()._mutate_github_json_with_retry(
                _wh().YT_PROPOSALS_URL, _mut_yt, f"YT audit {action} {idea_id}"
            )
            if matched == 0:
                msg_zero = "Riepilogo chiuso (nessuna proposta rimasta)." if action == "ytaudit_batch_ignore" else "Proposta già gestita o non trovata."
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": msg_zero})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if dispatch_mode:
                disp = _wh()._http_post(
                    _wh().YT_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"target_id": idea_id, "apply_mode": dispatch_mode}},
                    timeout=10,
                )
                if disp.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Applicazione avviata ({matched} video)!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore avvio workflow (HTTP {disp.status_code})."})
            else:
                toast = f"Ignorate {matched} proposte (nessun feedback negativo)." if new_status == "ignored" else f"Scartate {matched} proposte."
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": toast})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("sub_keep", "sub_cancel"):
        new_status = "active" if action == "sub_keep" else "cancelled"
        try:
            sub_item, already = _wh().update_subscription_status(idea_id, new_status)
            if not sub_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Abbonamento non trovato."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Già archiviato!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            if action == "sub_cancel":
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Abbonamento archiviato!"})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"❌ <b>Abbonamento segnato come disdetto:</b> {html.escape(sub_item.get('service', ''))}",
                    "parse_mode": "HTML",
                })
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Rinnovo confermato!"})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"✅ <b>Confermato attivo:</b> {html.escape(sub_item.get('service', ''))}",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("unsub_yes", "unsub_no"):
        new_status = "approved" if action == "unsub_yes" else "kept"
        try:
            u_item, already = _wh().update_pending_unsub(idea_id, new_status)
            if not u_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Servizio non trovato."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Scelta già registrata!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            if action == "unsub_yes":
                r = _wh()._http_post(_wh().UNSUB_DISPATCH_URL, headers=_wh()._gh_headers(), json={"ref": "main", "inputs": {"unsub_id": idea_id}}, timeout=10)
                if r.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Disiscrizione avviata!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                    _wh().tg_post("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"🚫 <b>Disiscrizione in corso da:</b> {html.escape(u_item.get('sender_name', ''))}",
                        "parse_mode": "HTML",
                    })
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio disiscrizione."})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Servizio mantenuto."})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"✅ <b>Mantenuto attivo:</b> {html.escape(u_item.get('sender_name', ''))} (non te lo riproporrò).",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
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

            rep_item, already = _wh()._mutate_github_json_with_retry(
                _wh().PENDING_REPLIES_URL, _mut_rep, f"Mark comment reply {idea_id} as {new_status}"
            )
            if not rep_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Risposta non trovata."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già eseguita!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return

            if action == "reply_send":
                r = _wh()._http_post(
                    _wh().SEND_REPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"reply_id": idea_id}},
                    timeout=10,
                )
                if r.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Invio risposta avviato!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio invio risposta."})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Risposta ignorata."})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action in ("mail_send", "mail_trash"):
        new_status = "approved" if action == "mail_send" else "discarded"
        try:
            mail_item, already = _wh().update_pending_mail(idea_id, new_status)
            if not mail_item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Email non trovata."})
                return
            if already:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già eseguita!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                return
            if action == "mail_send":
                r = _wh()._http_post(_wh().SEND_MAIL_DISPATCH_URL, headers=_wh()._gh_headers(), json={"ref": "main", "inputs": {"mail_id": idea_id}}, timeout=10)
                if r.status_code == 204:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Invio avviato!"})
                    _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                    _wh().tg_post("sendMessage", {
                        "chat_id": chat_id,
                        "text": f"📤 <b>Invio in corso</b> da <code>{html.escape(mail_item['sender_account'])}</code> a <code>{html.escape(mail_item['to_email'])}</code>...",
                        "parse_mode": "HTML",
                    })
                else:
                    _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio invio."})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Email cestinata."})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"🗑️ <b>Cestinata proposta per:</b> {html.escape(mail_item['curator_name'])}",
                    "parse_mode": "HTML",
                })
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action == "drvpub":
        sub = idea_id.split(":", 1)
        prop_id = sub[0]
        apply_mode = sub[1] if len(sub) > 1 else "all"
        wf_url = f"https://api.github.com/repos/{OWNER}/{REPO}/actions/workflows/apply_drive_social.yml/dispatches"
        try:
            r = requests.post(
                wf_url,
                headers=_wh()._gh_headers(),
                json={"ref": "main", "inputs": {"target_id": prop_id, "apply_mode": apply_mode}},
                timeout=10,
            )
            if r.status_code == 204:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Avviata azione ({apply_mode})!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore dispatch HTTP {r.status_code}"})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:120]}"})
        return

    if action in ("rate_top", "rate_low"):
        rating = "top" if action == "rate_top" else "low"
        try:
            item = _wh().update_quality_rating(idea_id, rating)
            if not item:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Brano non trovato in history.json."})
                return
            label = "🔥 Audio/Cover Top" if rating == "top" else "👎 Qualità bassa"
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Feedback salvato: {label}"})
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        except Exception as e:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})
        return

    if action not in ("approve", "approve_grok", "approve_auto", "reject"):
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione non supportata."})
        return

    new_status = "approved" if action in ("approve", "approve_grok", "approve_auto") else "rejected"

    try:
        idea, already_done = _wh().update_history_and_get_idea(idea_id, new_status)
        if not idea:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea non trovata in history.json."})
            return

        if already_done:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione già registrata!"})
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            return

        safe_title = html.escape(str(idea["title"]))
        if action == "approve_auto":
            ok, artist_name = _wh().trigger_autonomous_translation_workflow(idea)
            if ok:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Creazione autonoma avviata!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        "⚡ <b>Creazione autonoma traduzione avviata:</b> " + safe_title
                        + "\n🎤 <b>Canale:</b> " + html.escape(artist_name)
                        + " | 🌍 <b>Lingua:</b> " + html.escape(str(idea.get("market", "Italian")))
                    ),
                    "parse_mode": "HTML",
                })
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio workflow traduzione autonoma."})
        elif action == "approve_grok" or (action == "approve" and _wh().is_translation_idea(idea)):
            ok, detail = _wh().trigger_grok_translation(idea)
            if ok:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Traduzione inviata a Grok Bot!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🤖 <b>Traduzione delegata a Grok Bot:</b> " + safe_title + "\n🌍 <b>Mercato:</b> " + html.escape(str(idea.get("market", ""))),
                    "parse_mode": "HTML",
                })
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore Grok Bot: {detail}"})
        elif action == "approve":
            ok, artist_name = _wh().trigger_music_workflow(idea)
            if ok:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Workflow avviato!"})
                _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
                _wh().tg_post("sendMessage", {
                    "chat_id": chat_id,
                    "text": "🚀 <b>Avviata generazione per:</b> " + safe_title + "\n🎤 <b>Canale:</b> " + html.escape(artist_name),
                    "parse_mode": "HTML",
                })
            else:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Errore avvio GitHub Actions."})
        else:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Idea scartata e salvata in memoria."})
            _wh().tg_post("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            _wh().tg_post("sendMessage", {
                "chat_id": chat_id,
                "text": "🗑️ <b>Scartata:</b> " + safe_title,
                "parse_mode": "HTML",
            })
    except Exception as e:
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Errore: {str(e)[:150]}"})



def handle_extra_message(msg):
    user_id = str(msg.get("from", {}).get("id", ""))
    if not _wh()._is_authorized(user_id):
        return False
    text = str(msg.get("text") or "").strip()
    low = text.lower()
    if not (text.startswith("/") or low.startswith(("ok ", "ko ")) or low in ("ok", "ko")):
        return False
    chat_id = msg["chat"]["id"]
    ctx = {
        "owner": OWNER,
        "repo": REPO,
        "gh_headers": _wh()._gh_headers(),
        "tg_post": _wh().tg_post,
        "trigger_music_workflow": _wh().trigger_music_workflow,
        "trigger_grok_translation": _wh().trigger_grok_translation,
    }
    handled = handle_extra_command(text, chat_id, ctx)
    if handled:
        _wh().record_command_usage(text, OWNER, REPO, ctx["gh_headers"], tg_post_fn=_wh().tg_post)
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
    _wh().tg_post("editMessageReplyMarkup", {
        "chat_id": chat_id,
        "message_id": message_id,
        "reply_markup": {"inline_keyboard": remaining_rows},
    })


def _handle_pending_quick_callback(action: str, data_payload: str, chat_id: int, message_id: int, cb_id: str, raw_cb_data: str = "", orig_msg: dict | None = None) -> bool:
    if action not in ("pend_ok", "pend_ko"):
        return False
    parts = str(data_payload or "").split(":", 1)
    if len(parts) != 2:
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "ID non valido"})
        _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": "⚠️ Formato callback pend_ok/pend_ko non valido."})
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
            res_it, already = _wh()._mutate_github_json_with_retry(_wh().YT_PROPOSALS_URL, _mut_yt, f"Pending {action} yt {item_id}")
            if not res_it:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta YT non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta YT <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta YT Audit già elaborata."
            elif is_ok:
                r = _wh()._http_post(
                    _wh().YT_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"target_id": item_id, "apply_mode": "all"}},
                    timeout=10,
                )
                status_txt = "✅ OK: proposta YT Audit approvata e workflow avviato." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta YT Audit cancellata/scartata (rejected)."

        elif kind == "idea":
            new_st = "approved" if is_ok else "rejected"
            idea_obj, already = _wh().update_history_and_get_idea(item_id, new_st)
            if not idea_obj:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Idea non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Idea <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if is_ok and not already:
                if _wh().is_translation_idea(idea_obj):
                    ok_g, det_g = _wh().trigger_grok_translation(idea_obj)
                    status_txt = f"✅ OK: idea approvata e inviata a Grok ({det_g}, ok={ok_g})."
                else:
                    ok_m, art_m = _wh().trigger_music_workflow(idea_obj)
                    status_txt = f"✅ OK: idea approvata e avviata ({art_m})." if ok_m else "✅ OK salvato (errore workflow)."
            else:
                status_txt = "🗑️ KO: idea scartata (rejected)." if not is_ok else "ℹ️ Già elaborata."

        elif kind == "unsub":
            new_st = "approved" if is_ok else "kept"
            u_obj, already = _wh().update_pending_unsub(item_id, new_st)
            if not u_obj:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Disiscrizione non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Disiscrizione <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if is_ok and not already:
                r = _wh()._http_post(
                    _wh().UNSUB_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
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
            res_sch, already = _wh()._mutate_github_json_with_retry(_wh().YT_SCHEDULE_PROPOSALS_URL, _mut_sch, f"Pending {action} sch {item_id}")
            if not res_sch:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta programmazione non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta programmazione <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta programmazione già elaborata."
            elif is_ok:
                r = _wh()._http_post(
                    _wh().YT_SCHEDULE_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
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
            res_pl, already = _wh()._mutate_github_json_with_retry(_wh().YT_PLAYLIST_PROPOSALS_URL, _mut_pl, f"Pending {action} pl {item_id}")
            if not res_pl:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta playlist non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Proposta playlist <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Proposta playlist già elaborata."
            elif is_ok:
                r = _wh()._http_post(
                    _wh().YT_PLAYLIST_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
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
            res_soc, already = _wh()._mutate_github_json_with_retry(_wh().SOCIAL_PROPOSALS_URL, _mut_soc, f"Social {action} {item_id}")
            if not res_soc:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Proposta social non trovata"})
                return True
            if already:
                status_txt = "ℹ️ Proposta Social Audit già elaborata."
            elif is_ok:
                r = _wh()._http_post(
                    _wh().SOCIAL_APPLY_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"proposal_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: proposta Social Audit approvata e in applicazione." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: proposta Social Audit scartata (rejected)."

        elif kind == "mail":
            new_st = "approved" if is_ok else "discarded"
            m_obj, already = _wh().update_pending_mail(item_id, new_st)
            if not m_obj:
                _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Email non trovata"})
                _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"❓ Email <code>{html.escape(item_id)}</code> non trovata.", "parse_mode": "HTML"})
                return True
            if already:
                status_txt = "ℹ️ Email già gestita in precedenza."
            elif is_ok:
                r = _wh()._http_post(
                    _wh().SEND_MAIL_DISPATCH_URL,
                    headers=_wh()._gh_headers(),
                    json={"ref": "main", "inputs": {"mail_id": item_id}},
                    timeout=10,
                )
                status_txt = "✅ OK: invio email curatore avviato." if r.status_code == 204 else f"✅ OK salvato (dispatch HTTP {r.status_code})."
            else:
                status_txt = "🗑️ KO: email cancellata/scartata (discarded)."

        else:
            _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Tipo non supportato"})
            _wh().tg_post("sendMessage", {"chat_id": chat_id, "text": f"⚠️ Tipo proposta <code>{html.escape(kind)}</code> non supportato.", "parse_mode": "HTML"})
            return True

        _wh()._remove_clicked_button_row(chat_id, message_id, raw_cb_data or f"{action}:{data_payload}", orig_msg)
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": status_txt[:180]})
        _wh().tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": f"{status_txt}\nID: <code>{html.escape(item_id)}</code>",
            "parse_mode": "HTML",
        })
        return True
    except Exception as exc:
        _wh().tg_post("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Errore KO/OK"})
        _wh().tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": f"❌ Errore su <code>{html.escape(item_id)}</code>: <code>{html.escape(str(exc)[:180])}</code>",
            "parse_mode": "HTML",
        })
        return True


