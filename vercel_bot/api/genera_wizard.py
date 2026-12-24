"""Wizard guidato 1-tap stateless per /genera su Telegram (inline buttons + ForceReply)."""
from __future__ import annotations

from api import channels
import html
import re
import time

_WIZARD_TAG_RE = re.compile(r"\[GENWIZ:([a-z0-9_]+):([a-z0-9_]+)\]", re.IGNORECASE)

CHANNEL_PRESETS: dict[str, list[tuple[str, str, str, str, str]]] = {
    # preset_id -> (label_btn, channel_display, genre, market, mode)
    "channel_b": [
        ("🔥 Brazilian Phonk / Funk", channels.B(), "Brazilian Phonk / Funk", "Italian", "music"),
        ("🏎️ Drift Phonk (145 BPM)", channels.B(), "Drift Phonk", "Italian", "music"),
        ("😂 Italian Meme Funk", channels.B(), "Italian Phonk / Meme Funk", "Italian", "music"),
    ],
    "channel_a": [
        ("🚀 Eurodance / Meme", channels.A(), "Eurodance / Meme Dance", "Italian", "music"),
        ("⚡ Hard Techno / EDM", channels.A(), "Hard Techno / EDM", "English", "music"),
        ("✨ Pop / Dance Viral", channels.A(), "Pop / Dance", "Italian", "music"),
    ],
    "trad": [
        ("⚡ Autonoma → Italiano (IT)", f"{channels.A()} (Traduzioni)", "Pop / Dance", "Italian", "trans_auto"),
        ("⚡ Autonoma → Ceco (CS)", f"{channels.A()} (Traduzioni)", "Pop / Dance", "Czech", "trans_auto"),
        ("⚡ Autonoma → Spagnolo (ES)", f"{channels.A()} (Traduzioni)", "Pop / Dance", "Spanish", "trans_auto"),
        ("🤖 Grok Bot → Italiano (IT)", f"{channels.A()} (Traduzioni)", "Pop / Dance", "Italian", "trans_grok"),
    ],
}

PRESET_INDEX: dict[tuple[str, str], tuple[str, str, str, str, str]] = {}
for _ch, _items in CHANNEL_PRESETS.items():
    for _idx, _row in enumerate(_items, start=1):
        PRESET_INDEX[(_ch, f"p{_idx}")] = _row


def build_genera_channel_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [{"text": f"🔥 {channels.B()} (Phonk / Funk)", "callback_data": "gen_wiz:ch:channel_b"}],
            [{"text": f"🎵 {channels.A()} (Meme / Dance)", "callback_data": "gen_wiz:ch:channel_a"}],
            [{"text": "🌍 Traduzione Multilingua", "callback_data": "gen_wiz:ch:trad"}],
        ]
    }


def _build_preset_keyboard(ch_key: str) -> dict:
    rows = []
    for idx, (label, _ch_disp, _genre, _mkt, _mode) in enumerate(CHANNEL_PRESETS.get(ch_key, []), start=1):
        rows.append([{"text": label, "callback_data": f"gen_wiz:go:{ch_key}:p{idx}"}])
    rows.append([{"text": "⬅️ Cambia canale", "callback_data": "gen_wiz:back:0"}])
    return {"inline_keyboard": rows}


def handle_genera_wizard_callback(
    action: str,
    payload: str,
    call_id: str,
    chat_id,
    message_id,
    tg_post,
) -> bool:
    if action != "gen_wiz":
        return False

    parts = str(payload or "").split(":")
    step = parts[0] if parts else ""

    if step == "back":
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Scegli il canale"})
        if message_id:
            tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": build_genera_channel_keyboard(),
            })
        return True

    if step == "ch" and len(parts) >= 2 and parts[1] in CHANNEL_PRESETS:
        ch_key = parts[1]
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Scegli genere o lingua"})
        if message_id:
            tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": _build_preset_keyboard(ch_key),
            })
        return True

    if step == "go" and len(parts) >= 3:
        ch_key, preset_id = parts[1], parts[2]
        spec = PRESET_INDEX.get((ch_key, preset_id))
        if not spec:
            tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Preset non valido."})
            return True
        label, ch_disp, genre, market, _mode = spec
        tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": f"Selezionato: {label}"})
        if message_id:
            tg_post("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": []},
            })
        tg_post("sendMessage", {
            "chat_id": chat_id,
            "text": (
                f"⚡ <b>Wizard /genera</b> <code>[GENWIZ:{ch_key}:{preset_id}]</code>\n"
                f"🎤 <b>Canale:</b> {html.escape(ch_disp)} | 🎵 {html.escape(genre)} | 🌍 {html.escape(market)}\n\n"
                f"✍️ <i>Rispondi a questo messaggio scrivendo solo il tema o titolo del brano:</i>"
            ),
            "parse_mode": "HTML",
            "reply_markup": {
                "force_reply": True,
                "selective": True,
                "input_field_placeholder": "Es. Tormentone Enrico Papi drop 145 BPM...",
            },
        })
        return True

    tg_post("answerCallbackQuery", {"callback_query_id": call_id, "text": "Azione wizard non riconosciuta."})
    return True


def handle_genera_wizard_reply(
    msg: dict,
    *,
    is_authorized_fn,
    tg_post,
    trigger_music_workflow,
    trigger_grok_translation,
    trigger_autonomous_translation_workflow,
) -> bool:
    """Intercetta la risposta testuale al ForceReply del wizard /genera e avvia il workflow."""
    user_id = str((msg.get("from") or {}).get("id", ""))
    if not is_authorized_fn(user_id):
        return False

    text = str(msg.get("text") or "").strip()
    if not text or text.startswith("/"):
        return False

    reply_msg = msg.get("reply_to_message")
    if not isinstance(reply_msg, dict):
        return False

    reply_text = str(reply_msg.get("text") or reply_msg.get("caption") or "")
    m = _WIZARD_TAG_RE.search(reply_text)
    if not m:
        return False

    ch_key = m.group(1).lower()
    preset_id = m.group(2).lower()
    spec = PRESET_INDEX.get((ch_key, preset_id))
    chat_id = msg["chat"]["id"]
    if not spec:
        tg_post("sendMessage", {"chat_id": chat_id, "text": "⚠️ Preset wizard non più valido. Riprova con /genera."})
        return True

    _label, ch_disp, genre, market, mode = spec
    idea = {
        "id": f"wiz_{int(time.time())}",
        "channel": ch_disp,
        "title": text[:60],
        "genre": genre,
        "prompt": text,
        "market": market,
        "summary": f"Avviato via Wizard /genera ({ch_disp} / {genre})",
    }

    if mode == "trans_auto":
        ok, artist_name = trigger_autonomous_translation_workflow(idea)
        out_msg = (
            f"⚡ <b>Traduzione autonoma avviata (Wizard)!</b>\n"
            f"🎤 <b>{html.escape(artist_name)}</b> | 🌍 <b>{html.escape(market)}</b>\n"
            f"📝 {html.escape(text[:140])}"
            if ok
            else "❌ Errore avvio workflow <code>translate_song_autonomous.yml</code>."
        )
    elif mode == "trans_grok":
        ok, detail = trigger_grok_translation(idea)
        out_msg = (
            f"🤖 <b>Traduzione inviata a Grok Bot (Wizard)!</b>\n"
            f"🌍 <b>{html.escape(market)}</b>\n📝 {html.escape(text[:140])}"
            if ok
            else f"❌ Errore invio a Grok Bot: {html.escape(str(detail))}"
        )
    else:
        ok, artist_name = trigger_music_workflow(idea)
        out_msg = (
            f"🚀 <b>Generazione avviata (Wizard)!</b>\n"
            f"🎤 <b>{html.escape(artist_name)}</b> | 🎵 {html.escape(genre)}\n"
            f"📝 {html.escape(text[:140])}"
            if ok
            else "❌ Errore avvio workflow <code>run_agent.yml</code>."
        )

    tg_post("sendMessage", {"chat_id": chat_id, "text": out_msg, "parse_mode": "HTML"})
    return True
