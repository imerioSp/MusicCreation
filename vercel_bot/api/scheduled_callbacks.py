"""Callback handler Telegram per i pulsanti di /scheduled (sched_move / sched_ok).

Modulo separato intenzionalmente dal webhook principale: mantiene la logica dei
callback sched_* riusabile/testabile e viene importato da ``api.webhook``.
Non accorparlo nel webhook senza aggiornare i riferimenti e i test.
"""
from __future__ import annotations

import requests


def handle_scheduled_callback(
    action: str,
    item_id: str,
    call_id: str,
    chat_id,
    message_id,
    owner: str,
    repo: str,
    gh_headers: dict,
    tg_post,
) -> bool:
    if action not in ("sched_ok", "sched_move"):
        return False

    # Pulsante OK: non fa nulla sul post e chiude i pulsanti della scheda
    if action == "sched_ok":
        tg_post("answerCallbackQuery", {
            "callback_query_id": call_id,
            "text": "✅ OK, programmazione invariata.",
        })
        if message_id:
            tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": []},
            })
        return True

    # Pulsante Riprogramma: avvia workflow dedicato di riprogrammazione
    dispatch_url = (
        f"https://api.github.com/repos/{owner}/{repo}"
        "/actions/workflows/apply_scheduled_reschedule.yml/dispatches"
    )
    try:
        disp = requests.post(
            dispatch_url,
            headers=gh_headers,
            json={"ref": "main", "inputs": {"item_id": str(item_id)}},
            timeout=10,
        )
        if disp.status_code == 204:
            tg_post("answerCallbackQuery", {
                "callback_query_id": call_id,
                "text": "📅 Riprogrammazione avviata!",
            })
            if message_id:
                tg_post("editMessageReplyMarkup", {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reply_markup": {"inline_keyboard": []},
                })
        else:
            tg_post("answerCallbackQuery", {
                "callback_query_id": call_id,
                "text": f"❌ Errore avvio workflow (HTTP {disp.status_code}).",
            })
    except Exception as exc:
        tg_post("answerCallbackQuery", {
            "callback_query_id": call_id,
            "text": f"❌ Errore: {str(exc)[:140]}",
        })
    return True
