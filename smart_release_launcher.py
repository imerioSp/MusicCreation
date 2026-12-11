"""
Smart Release Launcher 1-Tap (0 token AI):
Programma in un colpo solo YouTube 16:9 + YouTube Short + Buffer (IG Reels / TikTok / Threads)
usando gli slot sincronizzati cross-platform di `smart_scheduler.compute_release_day_sync_schedule()`.
"""
from __future__ import annotations

import html
import os
import re
from datetime import datetime, timezone
from typing import Any

import buffer_spotify_relaunch as bsr
import notify_buffer as nb
import smart_scheduler
import yt_audit_common as yac
from core_utils import atomic_write_json, load_json_safe, send_telegram_resilient
from state_paths import state_path

HISTORY_FILE = state_path("history.json")
TARGET_ID = os.environ.get("TARGET_ID", "").strip()
FORCE_RESCHEDULE = os.environ.get("FORCE_RESCHEDULE", "false").strip().lower() in ("1", "true", "yes")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")


def find_history_track(history: list[Any], target_id: str) -> dict[str, Any] | None:
    """Trova il brano in history.json per id esatto, slug o titolo normalizzato."""
    tid = str(target_id or "").strip()
    if not tid or not isinstance(history, list):
        return None
    norm_tid = _norm(tid)

    for item in reversed(history):
        if isinstance(item, dict) and str(item.get("id") or "").strip() == tid:
            return item
    for item in reversed(history):
        if not isinstance(item, dict):
            continue
        slug = _norm(item.get("slug") or "")
        title = _norm(item.get("title") or "")
        if norm_tid and (slug == norm_tid or title == norm_tid or (len(norm_tid) >= 4 and (norm_tid in slug or norm_tid in title))):
            return item
    return None


def _is_youtube_short_video(item: dict[str, Any]) -> bool:
    """Deduce se un video YouTube e' uno Short (euristica unificata: durata+aspect+marker)."""
    content = item.get("contentDetails") or {}
    dur_iso = str(content.get("duration") or "").strip()
    snippet = item.get("snippet") or {}
    title = str(snippet.get("title") or "")
    desc = str(snippet.get("description") or "")
    return yac.is_youtube_short(duration_iso=dur_iso, title=title, description=desc)


def _outcome(ok: bool, text: str, *, level: str = "") -> dict[str, Any]:
    return {"ok": bool(ok), "level": level or ("ok" if ok else "err"), "text": str(text)}


def _schedule_youtube_videos(
    track: dict[str, Any],
    channel_key: str,
    plan: dict[str, dict[str, str]],
    *,
    force_reschedule: bool = False,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    vids = [str(v).strip() for v in (track.get("youtube_video_ids") or []) if str(v).strip()]
    if not vids:
        return [_outcome(False, "YouTube: nessun video_id salvato in history.json")]

    yt = yac.get_youtube_service(channel_key)
    if not yt:
        return [_outcome(False, f"YouTube: credenziali mancanti per {channel_key}")]

    now = now_utc or datetime.now(timezone.utc)
    outcomes: list[dict[str, Any]] = []
    used_slots: set[str] = set()
    for vid in vids[:2]:
        try:
            resp = yt.videos().list(part="status,contentDetails,snippet", id=vid).execute()
            items = resp.get("items") or []
            if not items:
                outcomes.append(_outcome(False, f"YT ({vid}): non trovato"))
                continue
            item = items[0]
            is_short = _is_youtube_short_video(item)
            slot_key = "youtube_short" if is_short else "youtube"
            # Evita di assegnare due video allo stesso slot.
            if slot_key in used_slots:
                slot_key = "youtube" if slot_key == "youtube_short" else "youtube_short"
                is_short = slot_key == "youtube_short"
            used_slots.add(slot_key)
            slot = plan[slot_key]
            kind_lbl = "YT Short" if is_short else "YT 16:9"

            cur_status = item.get("status") or {}
            privacy = str(cur_status.get("privacyStatus") or "").lower()
            existing_pub = smart_scheduler.parse_utc_iso(cur_status.get("publishAt", ""))

            if privacy != "private":
                outcomes.append(_outcome(True, f"{kind_lbl} ({vid}): già {privacy}"))
                continue
            if existing_pub and existing_pub > now and not force_reschedule:
                outcomes.append(_outcome(True, f"{kind_lbl} ({vid}): già programmato ({cur_status.get('publishAt')})"))
                continue

            new_status: dict[str, Any] = {
                "privacyStatus": "private",
                "publishAt": slot["iso_utc"],
                "selfDeclaredMadeForKids": bool(cur_status.get("selfDeclaredMadeForKids", False)),
                "embeddable": bool(cur_status.get("embeddable", True)),
            }
            if "containsSyntheticMedia" in cur_status:
                new_status["containsSyntheticMedia"] = bool(cur_status["containsSyntheticMedia"])
            yt.videos().update(part="status", body={"id": vid, "status": new_status}).execute()
            outcomes.append(_outcome(True, f"{kind_lbl} ({vid}): {slot['label']}"))
        except Exception as exc:
            outcomes.append(_outcome(False, f"YT ({vid}): {str(exc)[:110]}"))
    return outcomes



def _schedule_buffer_channels(
    track: dict[str, Any],
    channel_key: str,
    artist: str,
    plan: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    token = (
        os.environ.get("BUFFER_API_ITPHONK", "").strip()
        if channel_key == "itphonk"
        else os.environ.get("BUFFER_API_TOKEN", "").strip()
    )
    if not token:
        return [_outcome(False, f"Buffer: token mancante per {artist}")]

    folder_name = str(track.get("drive_folder") or "").strip()
    files = nb.get_drive_files(folder_name) if folder_name else []
    short_file = nb.find_drive_file(files, ("short_18s", "tiktok", "9x16"), (".mp4", ".mov")) if files else None
    cover_file = nb.find_drive_file(files, ("cover", "thumb_9x16"), (".jpg", ".jpeg", ".png")) if files else None
    video_url = nb.drive_direct_url(folder_name, short_file) if (folder_name and short_file) else ""
    image_url = nb.drive_direct_url(folder_name, cover_file) if (folder_name and cover_file) else ""

    title = str(track.get("title") or track.get("slug") or "New Track").strip()
    smart_base = os.environ.get("SMART_LINK_BASE_URL", "https://music-creation-psi.vercel.app").strip()
    copies = bsr.build_relaunch_copies(
        {
            "title": title,
            "artist": artist,
            "spotify_url": str(track.get("spotify_url") or track.get("youtube_url") or ""),
        },
        smart_link_base=smart_base,
    )

    outcomes: list[dict[str, Any]] = []
    with nb.use_buffer_token(token):
        try:
            channels = nb.get_buffer_channels()
        except Exception as exc:
            return [_outcome(False, f"Buffer canali non leggibili: {str(exc)[:120]}")]

        for ch in channels:
            svc = str(ch.get("service") or "").lower()
            if svc not in ("instagram", "tiktok", "threads"):
                continue
            slot = plan.get(svc)
            if not slot:
                outcomes.append(_outcome(False, f"{svc.upper()}: slot mancante nel piano"))
                continue
            if svc in ("instagram", "tiktok") and not video_url:
                outcomes.append(_outcome(False, f"{svc.upper()}: video 9:16 non trovato su Drive"))
                continue
            try:
                audio_id = ""
                if svc == "instagram":
                    matched = nb.find_confident_instagram_audio(ch["id"], title, artist)
                    if matched and matched.get("id"):
                        audio_id = str(matched["id"])
                res = nb.create_buffer_post(
                    ch["id"],
                    svc,
                    copies[svc],
                    video_url=video_url if svc in ("instagram", "tiktok") else "",
                    image_url=image_url if svc == "threads" else "",
                    audio_id=audio_id,
                    due_at=slot["iso_utc"],
                )
                if res.get("message"):
                    outcomes.append(_outcome(False, f"{svc.upper()}: {str(res['message'])[:100]}"))
                else:
                    outcomes.append(_outcome(True, f"{svc.upper()}: {slot['label']}"))
            except Exception as exc:
                outcomes.append(_outcome(False, f"{svc.upper()}: {str(exc)[:100]}"))
    return outcomes or [_outcome(False, "Buffer: nessun canale IG/TikTok/Threads attivo")]



def launch_smart_release(
    target_id: str,
    *,
    history_path: str = HISTORY_FILE,
    force_reschedule: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    now = now_utc or datetime.now(timezone.utc)
    raw = load_json_safe(history_path, [])
    history = raw if isinstance(raw, list) else []
    track = find_history_track(history, target_id)
    if not track:
        raise ValueError(f"Brano '{target_id}' non trovato in {history_path}.")

    if track.get("release_launched_at") and not force_reschedule:
        return {
            "ok": True,
            "already_launched": True,
            "title": str(track.get("title") or target_id),
            "outcomes": [f"â„¹ï¸ Release giÃ  lanciata il {track['release_launched_at']}."],
        }

    artist = str(track.get("channel") or track.get("artist") or "spim ai project").strip()
    channel_key = "itphonk" if "itphonk" in artist.lower() else "spim"
    market = str(track.get("market") or "Italian").strip() or "Italian"

    # Raccoglie backlog YouTube per garantire gap >= 24h da altri brani diversi
    booked_by_plat: dict[str, list[datetime]] = {}
    yt = yac.get_youtube_service(channel_key)
    if yt:
        try:
            tz = smart_scheduler.resolve_timezone(market)
            yt_sched = smart_scheduler.analyze_youtube_channel_schedule(yt, tz=tz)
            booked_by_plat["youtube"] = list(yt_sched.get("booked_datetimes") or [])
        except Exception as exc:
            print(f"[warn][smart_release_launcher] backlog YT non letto: {exc}")

    plan = smart_scheduler.compute_release_day_sync_schedule(
        artist=artist,
        market=market,
        now_utc=now,
        booked_by_platform=booked_by_plat,
        min_gap_hours=24.0,
    )

    yt_outcomes = _schedule_youtube_videos(
        track, channel_key, plan, force_reschedule=force_reschedule, now_utc=now
    )
    buf_outcomes = _schedule_buffer_channels(track, channel_key, artist, plan)
    all_outcomes = yt_outcomes + buf_outcomes
    ok_count = sum(1 for o in all_outcomes if o.get("ok"))
    err_count = sum(1 for o in all_outcomes if not o.get("ok"))
    any_success = ok_count > 0
    launch_confirmed = any_success and err_count == 0
    if launch_confirmed:
        track["release_launched_at"] = now.isoformat()
    elif force_reschedule:
        # Un tentativo forzato fallito non deve lasciare il vecchio marker a bloccare i retry.
        track.pop("release_launched_at", None)
    track["release_schedule_plan"] = {
        k: v["iso_utc"] for k, v in plan.items()
    }
    atomic_write_json(history_path, history)

    title = str(track.get("title") or target_id)
    if launch_confirmed:
        status_line = "✅ <b>Smart Release Launcher Completato!</b>"
    elif any_success:
        status_line = "⚠️ <b>Smart Release Launcher: completato con errori, puoi riprovare</b>"
    else:
        status_line = "❌ <b>Smart Release Launcher: nessuna azione riuscita</b>"
    msg_lines = [
        status_line,
        f"🎵 <b>{html.escape(title)}</b> (<i>{html.escape(artist)}</i> · {html.escape(market)})",
        "",
        *[html.escape(o["text"]) for o in all_outcomes],
        "",
        "⏱️ Le uscite sono state programmate garantendo una distanza di almeno 24h dai brani precedenti (Buffer gestisce il proprio backlog automaticamente).",
        "🔗 Inviami il link Spotify quando è fuori e sincronizzerò automaticamente i link e le statistiche.",
    ]
    send_telegram_resilient("\n".join(msg_lines), log_prefix="SmartRelease")

    return {
        "ok": launch_confirmed,
        "already_launched": False,
        "title": title,
        "plan": {k: v["iso_utc"] for k, v in plan.items()},
        "outcomes": [o["text"] for o in all_outcomes],
    }


def main() -> int:
    if not TARGET_ID:
        raise ValueError("TARGET_ID mancante.")
    res = launch_smart_release(TARGET_ID, force_reschedule=FORCE_RESCHEDULE)
    print(f"âœ… Smart Release Launcher: {res['title']} -> {len(res['outcomes'])} azioni.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as err:
        send_telegram_resilient(
            f"âŒ <b>Errore Smart Release Launcher ({html.escape(TARGET_ID)}):</b>\n<code>{html.escape(str(err)[:240])}</code>",
            log_prefix="SmartRelease",
        )
        raise
