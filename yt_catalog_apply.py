"""Applica le correzioni approvate al catalogo YouTube."""

import channels
import html
from core_utils import YouTubeQuotaGuard, normalize_language_code
import json
import os
import re
from datetime import datetime, timedelta, timezone
import smart_scheduler
import yt_monetization

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from youtube.text import format_mm_ss as _format_mm_ss, strip_parenthetical_cues
from yt_audit_common import (
    HISTORY_FILE,
    PROPOSALS_FILE,
    get_youtube_service,
    load_json,
    sanitize_description,
    sanitize_tags,
    sanitize_title,
    save_json,
    tg_post_safe,
)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
TARGET_ID = os.environ.get("TARGET_ID", "").strip()
APPLY_MODE = os.environ.get("APPLY_MODE", "all").strip()
AUTO_POST_COMMENT = os.environ.get("AUTO_POST_COMMENT", "0").strip() == "1"



def _maybe_post_pinned_comment(yt, video_id: str, comment_text: str):
    """Se AUTO_POST_COMMENT=1, pubblica il commento suggerito sul video YouTube."""
    text = (comment_text or "").strip()
    if not AUTO_POST_COMMENT or not text:
        return False
    try:
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": text[:500],
                        }
                    },
                }
            },
        ).execute()
        return True
    except Exception as e:
        print(f"[!] Impossibile pubblicare commento su {video_id}: {e}")
        return False


def _recover_lyrics_and_sections(video_id: str, existing_desc: str, duration_s: float = 0.0) -> str:
    """Recupera testo e/o sezioni solo se gia presenti in history.json o nella descrizione; mai inventa."""
    recovered_lyrics = ""
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                hist = json.load(f)
            if isinstance(hist, list):
                for item in reversed(hist):
                    vids = item.get("youtube_video_ids") or []
                    if video_id in vids:
                        raw_l = str(item.get("lyrics") or "").strip()
                        marker = "=== GEMINI LYRICS & ARRANGEMENT ==="
                        if marker in raw_l:
                            raw_l = raw_l.split(marker, 1)[1].strip()
                        if raw_l:
                            recovered_lyrics = raw_l
                        break
        except Exception:
            recovered_lyrics = ""

    if not recovered_lyrics and existing_desc:
        m = re.search(r"(?:Testo\s*/\s*Lyrics|Lyrics|Testo)\s*:\s*(.+)", existing_desc, flags=re.IGNORECASE | re.DOTALL)
        if m:
            candidate = m.group(1).strip()
            if len(candidate) >= 40:
                recovered_lyrics = candidate

    parts = []
    if recovered_lyrics and "sezioni / capitoli:" not in existing_desc.lower():
        sections = []
        for line in recovered_lyrics.splitlines():
            s = line.strip()
            if s.startswith("[") and s.endswith("]") and len(s) <= 40:
                lbl = s[1:-1].strip()
                if lbl and lbl not in sections:
                    sections.append(lbl)
        if duration_s >= 30.0 and len(sections) >= 3:
            step = duration_s / len(sections)
            if step >= 10.0:
                ch_lines = ["⏱️ Sezioni / Capitoli:", f"0:00 {sections[0]}"]
                for idx, sec_name in enumerate(sections[1:], start=1):
                    ch_lines.append(f"{_format_mm_ss(idx * step)} {sec_name}")
                parts.append("\n".join(ch_lines))

    if recovered_lyrics and "testo / lyrics:" not in existing_desc.lower() and recovered_lyrics not in existing_desc:
        clean_rec = strip_parenthetical_cues(recovered_lyrics)
        if clean_rec:
            parts.append(f"🎤 Testo / Lyrics:\n{clean_rec}")

    return "\n\n".join(parts).strip()


def _apply_ai_sponsorship_and_monetization(
    youtube,
    video_id: str,
    snippet: dict,
    status: dict,
    *,
    channel_key: str = "",
    set_paid_placement: bool = True,
) -> dict:
    """Imposta compliance no-paid-placement e attiva la monetizzazione via Partner API se disponibile."""
    return yt_monetization.ensure_video_monetization(
        youtube,
        video_id,
        title=str((snippet or {}).get("title") or video_id),
        channel_key=channel_key,
        set_paid_placement=set_paid_placement,
    )


def _format_channel_keywords_apply(keywords, max_chars: int = 480) -> str:
    parts = []
    seen = set()
    used = 0
    for raw in keywords or []:
        kw = re.sub(r'["<>#]', "", str(raw or "")).strip()
        kw = re.sub(r"\s+", " ", kw)
        if not kw or kw.lower() in seen:
            continue
        token = f'"{kw}"' if " " in kw else kw
        add_len = len(token) + (1 if parts else 0)
        if used + add_len > max_chars:
            continue
        seen.add(kw.lower())
        parts.append(token)
        used += add_len
    return " ".join(parts)


def apply_channel_meta(p: dict) -> list:
    """Aggiorna brandingSettings del canale preservando tutti i campi esistenti non modificati."""
    yt = get_youtube_service(p["channel"])
    if not yt:
        raise RuntimeError(f"Credenziali YouTube mancanti per {p['channel']}.")

    cur_resp = yt.channels().list(part="brandingSettings,snippet", mine=True).execute()
    items = cur_resp.get("items", [])
    if not items:
        raise RuntimeError(f"Canale {p['channel']} non trovato.")

    ch_id = items[0]["id"]
    branding = dict(items[0].get("brandingSettings") or {})
    ch_brand = dict(branding.get("channel") or {})
    new = p.get("proposed") or {}

    if new.get("new_description"):
        ch_brand["description"] = str(new["new_description"]).strip()[:1000]
    if new.get("new_keywords"):
        kw_str = _format_channel_keywords_apply(new["new_keywords"])
        if kw_str:
            ch_brand["keywords"] = kw_str
    channel_lang = normalize_language_code(new.get("default_language"))
    if channel_lang:
        ch_brand["defaultLanguage"] = channel_lang
    if new.get("country"):
        ch_brand["country"] = str(new["country"]).strip().upper()[:2]
    if new.get("recommended_trailer_video_id"):
        ch_brand["unsubscribedTrailer"] = str(new["recommended_trailer_video_id"]).strip()

    branding["channel"] = ch_brand
    yt.channels().update(
        part="brandingSettings",
        body={"id": ch_id, "brandingSettings": branding},
    ).execute()
    return ["Channel SEO"]



def _resolve_safe_publish_at(
    yt,
    channel_key: str,
    proposed_publish_at: str,
    proposed_label: str = "",
    is_short: bool = False,
    market: str = "Italian",
    min_gap_hours: float = 24.0,
) -> tuple[str, str]:
    """Verifica che publishAt sia futuro e distante >=24h dagli altri video programmati; altrimenti ricalcola lo slot."""
    now_utc = datetime.now(timezone.utc)
    tz = smart_scheduler.resolve_timezone(market or "Italian")
    sched_info = smart_scheduler.analyze_youtube_channel_schedule(yt, tz=tz)
    booked_yt = list(sched_info.get("booked_datetimes") or [])

    cand_dt = smart_scheduler.parse_utc_iso(proposed_publish_at)
    if (
        cand_dt
        and cand_dt > (now_utc + timedelta(minutes=30))
        and not smart_scheduler.has_schedule_conflict(cand_dt, booked_yt, min_gap_hours=min_gap_hours)
    ):
        lbl = proposed_label
        if not lbl:
            day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
            loc = cand_dt.astimezone(tz)
            lbl = f"{day_names[loc.weekday()]} {loc.strftime('%d/%m %H:%M %Z')}"
        return cand_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), lbl

    artist_label = channels.B() if channel_key == "channel_b" else channels.A()
    plat = "youtube_short" if is_short else "youtube"
    return smart_scheduler.compute_best_schedule(
        plat,
        artist=artist_label,
        market=market or "Italian",
        now_utc=now_utc,
        min_lead_hours=2.0,
        preferred_local_hour=sched_info.get("best_hour"),
        preferred_weekdays=sched_info.get("best_weekdays"),
        booked_datetimes_utc=booked_yt,
        min_gap_hours=min_gap_hours,
        search_days=60,
    )



def _normalize_bcp47_lang(raw) -> str | None:
    """Wrapper di compatibilita per la normalizzazione lingua condivisa in core_utils."""
    return normalize_language_code(raw)


def _clean_tags_for_youtube(tags, max_total_chars: int = 450) -> list[str]:
    cleaned_raw = []
    for t in tags or []:
        s = re.sub(r'[<>",\r\n\t]+', " ", str(t or "")).strip()
        s = re.sub(r"\s+", " ", s)
        if s:
            cleaned_raw.append(s)
    return sanitize_tags(cleaned_raw, max_total_chars=max_total_chars)


def _extract_http_error_detail(err: Exception) -> str:
    content = getattr(err, "content", None)
    if content:
        try:
            raw = content.decode("utf-8", errors="ignore") if isinstance(content, (bytes, bytearray)) else str(content)
            payload = json.loads(raw)
            err_obj = payload.get("error") or {}
            msg = str(err_obj.get("message") or "").strip()
            errs = err_obj.get("errors") or []
            reason = str(errs[0].get("reason") or "").strip() if errs and isinstance(errs[0], dict) else ""
            if reason and msg:
                return f"{reason}: {msg}"
            if msg:
                return msg
        except Exception:
            pass
    return str(err)


def _build_clean_update_snippet(snippet: dict, new: dict, include_lang: bool = True, max_tag_chars: int = 450) -> dict:
    title = re.sub(r"[\x00-\x1f\x7f]", " ", sanitize_title(new.get("new_title") or snippet.get("title") or "")).strip()
    if not title:
        title = sanitize_title(snippet.get("title") or "Untitled Video")
    desc = re.sub(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]",
        "",
        sanitize_description(new.get("new_description", ""), original_description=snippet.get("description", "")),
    )
    cat_raw = str(new.get("category_id") or snippet.get("categoryId") or "10").strip()
    cat_id = cat_raw if cat_raw.isdigit() else "10"

    out = {
        "title": title[:100],
        "description": desc[:5000],
        "categoryId": cat_id,
    }
    tags = _clean_tags_for_youtube(new.get("new_tags") or snippet.get("tags") or [], max_total_chars=max_tag_chars)
    if tags:
        out["tags"] = tags

    if include_lang:
        dl = _normalize_bcp47_lang(new.get("default_language") or snippet.get("defaultLanguage"))
        dal = _normalize_bcp47_lang(new.get("default_audio_language") or snippet.get("defaultAudioLanguage"))
        if dl:
            out["defaultLanguage"] = dl
        if dal:
            out["defaultAudioLanguage"] = dal
    return out


def _http_error_status(err: Exception) -> int | None:
    """Estrae il codice HTTP da un HttpError di googleapiclient, se presente."""
    status = getattr(getattr(err, "resp", None), "status", None)
    if status is None:
        status = getattr(err, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def apply_delete(p: dict) -> list[str]:
    """Elimina un video solo con proposta esplicitamente approvata e doppia conferma registrata."""
    video_id = str(p.get("video_id") or "").strip()
    if not video_id:
        raise RuntimeError("Eliminazione senza video_id.")
    if str(p.get("action") or "").strip().lower() != "delete":
        raise RuntimeError(f"Eliminazione non ammessa: action={p.get('action')!r}.")
    if str(p.get("status") or "").strip().lower() != "approved_delete":
        raise RuntimeError(f"Eliminazione non approvata: status={p.get('status')!r}.")
    if not p.get("delete_confirmed_at"):
        raise RuntimeError("Eliminazione senza conferma doppia registrata.")
    yt = get_youtube_service(p["channel"])
    if not yt:
        raise RuntimeError(f"Credenziali YouTube mancanti per {p['channel']}.")

    # Guardia sullo stato reale: lo snapshot nella proposta può essere vecchio o non veritiero.
    try:
        live_resp = yt.videos().list(part="status,snippet", id=video_id).execute()
    except HttpError as e:
        if _http_error_status(e) == 404:
            return ["Già eliminato"]
        raise
    items = live_resp.get("items") if isinstance(live_resp, dict) else []
    items = items if isinstance(items, list) else []
    if not items:
        # Video non trovato: consideralo già eliminato, senza errore.
        return ["Già eliminato"]
    first = items[0] if isinstance(items[0], dict) else {}
    live_status = first.get("status") if isinstance(first.get("status"), dict) else {}

    privacy = str(live_status.get("privacyStatus") or "").strip().lower()
    if privacy != "public":
        raise RuntimeError(f"Eliminazione bloccata: video non pubblico (privacyStatus={privacy or 'assente'}).")
    publish_at = str(live_status.get("publishAt") or "").strip()
    if publish_at:
        pub_dt = smart_scheduler.parse_utc_iso(publish_at)
        if pub_dt is None or pub_dt > datetime.now(timezone.utc):
            raise RuntimeError(f"Eliminazione bloccata: video programmato (publishAt={publish_at}).")

    try:
        yt.videos().delete(id=video_id).execute()
    except HttpError as e:
        if _http_error_status(e) == 404:
            return ["Già eliminato"]
        raise
    return ["Eliminato"]


def apply_single(p, mode):
    if p.get("kind") == "channel_meta":
        return apply_channel_meta(p)
    if mode == "delete":
        return apply_delete(p)
    yt = get_youtube_service(p["channel"])
    if not yt:
        raise RuntimeError(f"Credenziali YouTube mancanti per {p['channel']}.")

    video_id = p["video_id"]
    new = p.get("proposed") or {}
    applied_parts = []

    if mode in ("all", "meta"):
        cur_resp = yt.videos().list(part="snippet,status", id=video_id).execute()
        items = cur_resp.get("items", [])
        if not items:
            raise RuntimeError(f"Video {video_id} non trovato.")
        snippet = items[0]["snippet"]
        status = items[0]["status"]

        update_snippet = _build_clean_update_snippet(snippet, new, include_lang=True, max_tag_chars=450)

        # Preserva i campi status esistenti (es. madeForKids/syntheticMedia) e modifica solo privacyStatus/publishAt.
        status_body = dict(status or {})
        for _k in ("uploadStatus", "failureReason", "rejectionReason"):
            status_body.pop(_k, None)
        status_body.setdefault("privacyStatus", status.get("privacyStatus", "public"))
        # Catalogo di contenuti generati con AI: la disclosure "contenuto sintetico"
        # deve risultare attiva anche se YouTube la restituisce assente o false.
        status_body["containsSyntheticMedia"] = True

        scheduled_label_applied = ""
        existing_pub_dt = smart_scheduler.parse_utc_iso(status.get("publishAt", ""))
        now_utc = datetime.now(timezone.utc)
        if existing_pub_dt and existing_pub_dt > now_utc:
            status_body["publishAt"] = status["publishAt"]
        elif new.get("publish_at") and str(status.get("privacyStatus", "")).lower() == "private":
            cur_meta = p.get("current") or {}
            safe_pub_utc, scheduled_label_applied = _resolve_safe_publish_at(
                yt,
                p["channel"],
                str(new["publish_at"]),
                proposed_label=str(new.get("publish_label") or ""),
                is_short=bool(cur_meta.get("is_short")),
                market=str(new.get("default_audio_language") or new.get("default_language") or cur_meta.get("default_language") or "Italian"),
                min_gap_hours=24.0,
            )
            # Su YouTube Data API v3, privacyStatus="private" + publishAt futuro imposta lo stato su "Programmato"
            status_body["privacyStatus"] = "private"
            status_body["publishAt"] = safe_pub_utc
            p["applied_publish_at"] = safe_pub_utc
        try:
            yt.videos().update(
                part="snippet,status,paidProductPlacementDetails",
                body={
                    "id": video_id,
                    "snippet": update_snippet,
                    "status": status_body,
                    "paidProductPlacementDetails": {"hasPaidProductPlacement": False},
                },
            ).execute()
        except Exception as upd_err:
            if "400" in str(upd_err):
                print(f"[!] Update 400 su {video_id} ({_extract_http_error_detail(upd_err)}), riprovo senza lang/tag lunghi...")
                fallback_snippet = _build_clean_update_snippet(snippet, new, include_lang=False, max_tag_chars=360)
                yt.videos().update(
                    part="snippet,status",
                    body={"id": video_id, "snippet": fallback_snippet, "status": status_body},
                ).execute()
            else:
                raise
        applied_parts.append("SEO+Config")
        if scheduled_label_applied:
            applied_parts.append(f"Programmato({scheduled_label_applied})")
        mon_res = _apply_ai_sponsorship_and_monetization(
            yt,
            video_id,
            update_snippet,
            status_body,
            channel_key=str(p.get("channel") or ""),
            set_paid_placement=False,
        )
        p["monetization_studio_url"] = mon_res.get("studio_url", "")
        if mon_res.get("enabled"):
            applied_parts.append("Monetizzazione")

    thumb_path = p.get("preview_thumb_path")
    if mode in ("all", "thumb"):
        if thumb_path and os.path.exists(thumb_path):
            media = MediaFileUpload(thumb_path, mimetype="image/jpeg")
            yt.thumbnails().set(videoId=video_id, media_body=media).execute()
            applied_parts.append("Copertina")
        elif mode == "thumb":
            raise FileNotFoundError(f"Anteprima copertina non trovata: {thumb_path}")

    if not applied_parts:
        raise RuntimeError(f"Nessuna modifica applicata per mode={mode}.")

    if thumb_path and os.path.exists(thumb_path):
        os.remove(thumb_path)
    p["preview_thumb_path"] = None

    if mode in ("all", "meta"):
        _maybe_post_pinned_comment(yt, video_id, new.get("pinned_comment", ""))

    return applied_parts


def main():
    proposals = load_json(PROPOSALS_FILE, [])
    history = load_json(HISTORY_FILE, [])

    if APPLY_MODE == "batch_all":
        targets = [p for p in proposals if p.get("batch_id") == TARGET_ID and p.get("status") == "approved_batch"]
        effective_mode = "all"
    elif APPLY_MODE == "batch_meta":
        targets = [p for p in proposals if p.get("batch_id") == TARGET_ID and p.get("status") == "approved_batch_meta"]
        effective_mode = "meta"
    elif APPLY_MODE == "delete":
        targets = [
            p for p in proposals
            if p.get("id") == TARGET_ID and p.get("status") == "approved_delete"
        ]
        effective_mode = "delete"
    else:
        targets = [p for p in proposals if p.get("id") == TARGET_ID]
        effective_mode = APPLY_MODE

    quota_guard = YouTubeQuotaGuard()
    results = []
    for idx_t, p in enumerate(targets):
        est_units = quota_guard.estimate_proposal_cost(p, effective_mode)
        if len(targets) > 1 and not quota_guard.can_afford(est_units):
            rem = len(targets) - idx_t
            results.append(
                f"⏸️ Quota YouTube API prudenziale raggiunta ({quota_guard.used_units}/{quota_guard.max_units} unità): "
                f"{rem} proposte lasciate in coda per il prossimo giro."
            )
            break
        try:
            parts = apply_single(p, effective_mode)
            quota_guard.consume(est_units, label=str(p.get("video_id") or p.get("id") or ""))
            p["status"] = f"applied_{effective_mode}"
            p["applied_at"] = datetime.now(timezone.utc).isoformat()
            is_channel_meta = p.get("kind") == "channel_meta"
            history.append({
                "proposal_id": p["id"],
                "kind": p.get("kind", "video"),
                "channel": p["channel"],
                "video_id": p["video_id"],
                "applied_mode": effective_mode,
                "applied_parts": parts,
                "prompt_version": p.get("prompt_version", 1),
                "applied_at": datetime.now(timezone.utc).isoformat(),
                "deleted": effective_mode == "delete",
                "views_before": (p.get("current") or {}).get("views", 0),
                "views_per_day_before": (p.get("current") or {}).get("views_per_day", 0.0),
                "evaluated": is_channel_meta,
            })
            if effective_mode == "delete":
                results.append(
                    f"🗑️ <code>{html.escape(str(p['video_id']))}</code> eliminato"
                    f" ({html.escape(str((p.get('current') or {}).get('title') or '')[:80])})"
                )
            elif is_channel_meta:
                results.append(f"✅ 🏛️ Canale <b>{html.escape(str(p['channel']))}</b> ({' + '.join(parts)})")
            else:
                pin_txt = (p.get("proposed") or {}).get("pinned_comment", "").strip()
                line = f"✅ https://youtu.be/{p['video_id']} ({' + '.join(parts)})"
                mon_url = str(
                    p.get("monetization_studio_url")
                    or yt_monetization.studio_monetization_url(p.get("video_id", ""))
                ).strip()
                if mon_url and "Monetizzazione" not in parts:
                    line += f'\n   💰 <a href="{html.escape(mon_url, quote=True)}">Attiva monetizzazione (YouTube Studio)</a>'
                if pin_txt and effective_mode in ("all", "meta"):
                    line += f"\n   💬 <i>Commento da fissare:</i> <code>{html.escape(pin_txt[:180])}</code>"
                results.append(line)
        except Exception as e:
            p["status"] = "error"
            results.append(f"❌ {p['video_id']}: {html.escape(_extract_http_error_detail(e)[:260])}")

    save_json(PROPOSALS_FILE, proposals)
    save_json(HISTORY_FILE, history)

    if results and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        tg_post_safe(
            TELEGRAM_TOKEN,
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": "🛠️ <b>Ottimizzazioni YouTube applicate:</b>\n" + "\n".join(results),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )


if __name__ == "__main__":
    main()
