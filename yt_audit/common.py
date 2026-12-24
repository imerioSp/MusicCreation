"""Helper condivisi dell audit YouTube."""

import channels
import html
import os
import re
from datetime import datetime, timezone

from core_utils import clip_text, load_json, save_json

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from state_paths import state_path
from yt_audit.description import sanitize_youtube_description

PROPOSALS_FILE = state_path("yt_audit_proposals.json")
HISTORY_FILE = state_path("yt_audit_history.json")
PROMPTS_FILE = state_path("yt_audit_prompts.json")
PREVIEWS_DIR = "yt_audit_previews"


def parse_iso8601_duration_seconds(duration_iso: str) -> int | None:
    """Converte una durata ISO8601 YouTube (PT#H#M#S) in secondi."""
    import re as _re
    m = _re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", str(duration_iso or "").strip())
    if not m:
        return None
    total = int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return total if total > 0 else 0


def is_youtube_short(
    *,
    duration_seconds: int | float | None = None,
    duration_iso: str = "",
    width: int | None = None,
    height: int | None = None,
    title: str = "",
    description: str = "",
) -> bool:
    """Euristica unificata: Short se durata <= 180s e (aspect verticale o non noto) oppure marker #shorts."""
    dur = duration_seconds
    if dur is None and duration_iso:
        dur = parse_iso8601_duration_seconds(duration_iso)
    try:
        dur = int(dur) if dur is not None else None
    except Exception:
        dur = None

    aspect_vertical = None
    try:
        if width and height:
            aspect_vertical = int(height) > int(width)
    except Exception:
        aspect_vertical = None

    title_l = str(title or "").lower()
    desc_l = str(description or "").lower()
    has_marker = "#shorts" in title_l or "#shorts" in desc_l or "#short" in title_l

    if dur is not None and dur > 0:
        if dur <= 180:
            if aspect_vertical is True:
                return True
            if aspect_vertical is False:
                return False
            return True
        return False

    return has_marker


def days_since(iso_str):
    if not iso_str:
        return 30.0
    try:
        dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(1.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
    except Exception:
        return 30.0


def get_youtube_service(channel_key):
    token_env = channels.env_name("YT_REFRESH_TOKEN", "channel_b") if channel_key == "channel_b" else channels.env_name("YT_REFRESH_TOKEN", "channel_a")
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get(token_env)
    if not all([client_id, client_secret, refresh_token]):
        print(f"[!] Credenziali mancanti per {channel_key} ({token_env}).")
        return None
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=None,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def sanitize_title(title: str) -> str:
    cleaned = re.sub(r"[<>]", "", str(title or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100]


def sanitize_description(description: str, original_description: str = "") -> str:
    """Wrapper retrocompatibile della utility condivisa ``sanitize_youtube_description``."""
    return sanitize_youtube_description(
        description,
        original_description=original_description,
        preserve_links=bool(original_description),
    )


def sanitize_tags(tags, max_total_chars: int = 480, max_count: int = 25) -> list[str]:
    """Rispetta il limite YouTube di 500 caratteri totali (inclusi separatori/virgolette) e rimuove caratteri vietati."""
    result = []
    seen = set()
    total_chars = 0
    for raw in tags or []:
        t = re.sub(r"[<>]", "", str(raw or "").lstrip("#")).strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        key = t.lower()
        if key in seen:
            continue
        # YouTube conta le virgolette attorno ai tag con spazi + la virgola separatrice
        cost = len(t) + (2 if " " in t else 0) + (1 if result else 0)
        if total_chars + cost > max_total_chars:
            continue
        seen.add(key)
        result.append(t)
        total_chars += cost
        if len(result) >= max_count:
            break
    return result


def telegram_credentials() -> tuple[str, str]:
    """Legge le credenziali Telegram dall'ambiente (token, chat_id)."""
    return (
        os.environ.get("TELEGRAM_TOKEN", "").strip(),
        os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
    )


def youtube_artist_label(channel_key: str | None) -> str:
    """Etichetta artista coerente per i canali YouTube (channel_a/channel_b)."""
    return channels.B() if str(channel_key or "").strip() == "channel_b" else channels.A()


def send_telegram_html(
    text: str,
    *,
    token: str | None = None,
    chat_id: str | None = None,
    reply_markup: dict | None = None,
    max_chars: int = 3900,
) -> bool:
    """Invia un messaggio HTML con le credenziali date o lette dall'ambiente.

    Ritorna ``False`` senza inviare nulla se token/chat_id mancano. Il troncamento
    a ``max_chars`` protegge dal limite Telegram; il fallback senza ``parse_mode``
    è gestito da :func:`tg_post_safe`.
    """
    tok, chat = telegram_credentials()
    tok = (token if token is not None else tok).strip()
    chat = (chat_id if chat_id is not None else chat).strip()
    if not tok or not chat:
        return False

    body = str(text or "")
    if max_chars and max_chars > 0:
        body = body[:max_chars]
    payload = {
        "chat_id": chat,
        "text": body,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    tg_post_safe(tok, "sendMessage", payload=payload)
    return True


def build_schedule_proposal_html(proposal: dict, default_min_gap_hours: float = 24.0) -> str:
    """Template Telegram per le proposte di programmazione dei video privati."""
    artist = proposal.get("artist") or youtube_artist_label(proposal.get("channel"))
    items = proposal.get("items") or []
    kept = proposal.get("kept_items") or []
    gap_h = int(round(float(proposal.get("min_gap_hours") or default_min_gap_hours)))

    lines = [
        f"⏰ <b>Proposta Programmazione Video Privati — {html.escape(artist)}</b>",
        f"🔒 Privati trovati: <b>{proposal.get('total_private', len(items) + len(kept))}</b> | "
        f"📅 Da programmare/spostare: <b>{len(items)}</b> | ⏱️ Distanza: <b>≥ {gap_h}h</b>",
    ]
    if proposal.get("latest_public_label"):
        lines.append(f"📌 Ultimo video pubblico: <code>{html.escape(proposal['latest_public_label'])}</code>")
    if kept:
        lines.append(f"✅ Già programmati correttamente (≥ {gap_h}h): <b>{len(kept)}</b>")

    lines.append("")
    for idx, it in enumerate(items[:18], start=1):
        vid = html.escape(str(it["video_id"]))
        title = html.escape(clip_text(it.get("title", vid), 58))
        badge = "🔄" if it.get("current_label") else "🆕"
        kind = "Short" if it.get("is_short") else "16:9"
        old_txt = f" (era <code>{html.escape(it['current_label'])}</code>)" if it.get("current_label") else ""
        lines.append(
            f'{idx}. {badge} <a href="https://youtu.be/{vid}">{title}</a> [{kind}]\n'
            f'   ➡️ <b>{html.escape(it["proposed_label"])}</b>{old_txt} — <i>{html.escape(it.get("reason", ""))}</i>'
        )
    if len(items) > 18:
        lines.append(f"<i>… e altri {len(items) - 18} video privati in proposta.</i>")

    out = []
    cur_len = 0
    for ln in lines:
        add = len(ln) + (1 if out else 0)
        if cur_len + add > 3850:
            out.append("<i>… (elenco abbreviato per limite Telegram)</i>")
            break
        out.append(ln)
        cur_len += add
    return "\n".join(out)


def build_schedule_result_html(target: dict, result: dict) -> str:
    """Template Telegram per l'esito dell'applicazione di una programmazione."""
    artist = target.get("artist") or youtube_artist_label(target.get("channel"))
    lines = [
        f"✅ <b>Programmazione YouTube applicata ({html.escape(artist)})</b>",
        f"• ⏰ Video programmati: <b>{len(result['scheduled'])}</b> (distanza ≥ 24h)",
    ]
    for it in result["scheduled"][:15]:
        vid = html.escape(str(it["video_id"]))
        title = html.escape(str(it.get("title", vid))[:50])
        lines.append(
            f'• <a href="https://youtu.be/{vid}">{title}</a> → '
            f'<b>{html.escape(it.get("proposed_label", it["proposed_publish_at"]))}</b>'
        )
    if result["skipped"]:
        lines.append(f"• ⏭️ Saltati: <code>{html.escape(', '.join(result['skipped'][:5]))}</code>")
    if result["errors"]:
        lines.append(
            f"• ⚠️ Errori ({len(result['errors'])}): "
            f"<code>{html.escape(result['errors'][0][:160])}</code>"
        )
    return "\n".join(lines)


def build_schedule_empty_html(summary: str) -> str:
    """Template Telegram per l'audit senza nuove programmazioni necessarie."""
    return (
        f"⏰ <b>Verifica Video Privati completata</b>\n"
        f"✅ Nessuna nuova programmazione richiesta ({html.escape(str(summary or ''))})."
    )


def build_schedule_error_html(proposal_id: str, error: str) -> str:
    """Template Telegram per gli errori di applicazione della programmazione."""
    return (
        f"❌ <b>Errore apply programmazione ({html.escape(str(proposal_id or ''))}):</b>\n"
        f"<code>{html.escape(str(error)[:240])}</code>"
    )


def tg_post_safe(token: str, method: str, payload=None, files=None, data=None):
    """Invia a Telegram con fallback automatico senza parse_mode se Telegram rifiuta l'HTML."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    r = requests.post(url, json=payload, files=files, data=data, timeout=25)
    if r.status_code == 400 and ((payload and payload.get("parse_mode")) or (data and data.get("parse_mode"))):
        if payload:
            fallback = dict(payload)
            fallback.pop("parse_mode", None)
            r = requests.post(url, json=fallback, timeout=25)
        elif data:
            fallback_data = dict(data)
            fallback_data.pop("parse_mode", None)
            if files:
                for fobj in files.values():
                    if hasattr(fobj, "seek"):
                        fobj.seek(0)
            r = requests.post(url, files=files, data=fallback_data, timeout=25)
    r.raise_for_status()
    return r.json()
