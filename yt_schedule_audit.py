import audit_cooldown
import html
import os
import time
from datetime import datetime, timedelta, timezone

import smart_scheduler
import yt_audit_common as yac
from core_utils import clip_text
from state_paths import state_path

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
NOTIFY_IF_EMPTY = os.environ.get("NOTIFY_IF_EMPTY", "1").strip().lower() not in ("0", "false", "no")
SCHEDULE_PROPOSALS_FILE = state_path("yt_schedule_proposals.json")
# Policy condivisa: max 3 uscite/giorno per piattaforma, distanza >= 6 ore.
MIN_GAP_HOURS = float(smart_scheduler.YT_MIN_GAP_HOURS)
MAX_PER_DAY = int(smart_scheduler.YT_MAX_PER_DAY)


def _format_local_label(dt_utc: datetime, tz) -> str:
    loc = dt_utc.astimezone(tz)
    day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
    return f"{day_names[loc.weekday()]} {loc.strftime('%d/%m %H:%M %Z')}"


def _ensure_min_gap(
    cand_utc: datetime,
    booked_utc: list[datetime],
    tz,
    min_gap_hours: float = MIN_GAP_HOURS,
    max_per_day: int = MAX_PER_DAY,
) -> tuple[datetime, str, str]:
    """Garantisce gap minimo e max uscite/giorno (policy condivisa)."""
    min_gap_sec = float(min_gap_hours) * 3600.0
    dt = cand_utc.astimezone(timezone.utc)
    for _ in range(400):
        blocking = [b for b in booked_utc if abs((dt - b).total_seconds()) < min_gap_sec]
        if blocking:
            dt = max(blocking) + timedelta(hours=min_gap_hours)
            continue
        day = dt.astimezone(tz).date()
        day_count = sum(1 for b in booked_utc if b.astimezone(tz).date() == day)
        if day_count >= max(1, int(max_per_day)):
            # passa al giorno dopo alla stessa ora locale
            local = dt.astimezone(tz)
            dt = (local + timedelta(days=1)).astimezone(timezone.utc)
            continue
        break
    iso_utc = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt, iso_utc, _format_local_label(dt, tz)


def fetch_channel_schedule_snapshot(youtube) -> tuple[list[dict], datetime | None]:
    """Recupera tutti i video privati del canale e la data dell'ultimo video pubblico."""
    ch_resp = youtube.channels().list(part="contentDetails", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        return [], None
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids = []
    next_page = None
    while len(video_ids) < 200:
        pl_resp = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads_id,
            maxResults=50,
            pageToken=next_page,
        ).execute()
        for it in pl_resp.get("items", []):
            vid = (it.get("contentDetails") or {}).get("videoId")
            if vid:
                video_ids.append(vid)
        next_page = pl_resp.get("nextPageToken")
        if not next_page:
            break

    private_videos = []
    latest_public_dt = None

    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        v_resp = youtube.videos().list(part="snippet,contentDetails,status", id=",".join(batch)).execute()
        for v in v_resp.get("items", []):
            snip = v.get("snippet") or {}
            status = v.get("status") or {}
            privacy = str(status.get("privacyStatus") or "").lower()
            pub_dt = smart_scheduler.parse_utc_iso(snip.get("publishedAt", ""))

            if privacy == "public":
                if pub_dt and (latest_public_dt is None or pub_dt > latest_public_dt):
                    latest_public_dt = pub_dt
                continue

            if privacy != "private":
                continue

            title = str(snip.get("title") or "")
            desc = str(snip.get("description") or "")
            dur = str((v.get("contentDetails") or {}).get("duration") or "")
            is_short = "#shorts" in title.lower() or "#shorts" in desc.lower() or (
                dur.startswith("PT") and "H" not in dur and "M" not in dur
            )
            private_videos.append({
                "video_id": v["id"],
                "title": title,
                "is_short": is_short,
                "uploaded_at": snip.get("publishedAt", ""),
                "publish_at": status.get("publishAt", ""),
                "default_language": snip.get("defaultLanguage") or "",
                "default_audio_language": snip.get("defaultAudioLanguage") or "",
            })

    return private_videos, latest_public_dt


def _format_booked_key(is_short: bool) -> str:
    return "youtube_short" if bool(is_short) else "youtube"


def _fmt_key(v: dict) -> str:
    return "youtube_short" if bool((v or {}).get("is_short")) else "youtube"


def plan_channel_private_schedule(
    channel_key: str,
    private_videos: list[dict],
    latest_public_dt: datetime | None = None,
    yt_sched_info: dict | None = None,
    now_utc: datetime | None = None,
    min_gap_hours: float = MIN_GAP_HOURS,
) -> dict:
    """
    Verifica i video privati del canale e propone nuovi slot assicurando >= 24h tra ogni video
    (incluso il distacco dall'ultimo video pubblico e tra tutti i video programmati).
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    artist_label = "ItPhonk" if channel_key == "itphonk" else "spim ai project"
    tz = smart_scheduler.resolve_timezone("Italian")
    min_gap_sec = float(min_gap_hours) * 3600.0

    yt_sched_info = yt_sched_info or {}
    best_hour = yt_sched_info.get("best_hour")
    best_days = yt_sched_info.get("best_weekdays")

    anchor_booked_by_fmt: dict[str, list[datetime]] = {
        "youtube": [],
        "youtube_short": [],
    }
    if latest_public_dt is not None:
        anchor_booked_by_fmt["youtube"].append(latest_public_dt.astimezone(timezone.utc))

    scheduled_future = []
    unscheduled = []
    for v in private_videos or []:
        p_dt = smart_scheduler.parse_utc_iso(v.get("publish_at", ""))
        if p_dt and p_dt > now_utc:
            scheduled_future.append((p_dt, v))
        else:
            unscheduled.append(v)

    scheduled_future.sort(key=lambda x: x[0])
    unscheduled.sort(key=lambda x: str(x.get("uploaded_at") or ""))

    kept_items = []
    to_schedule: list[tuple[dict, str]] = []

    for p_dt, v in scheduled_future:
        fk = _format_booked_key(bool(v.get("is_short")))
        fmt_booked = anchor_booked_by_fmt.setdefault(fk, [])
        has_conflict = any(abs((p_dt - b).total_seconds()) < min_gap_sec for b in fmt_booked)
        if not has_conflict:
            fmt_booked.append(p_dt)
            kept_items.append({
                "video_id": v["video_id"],
                "title": v.get("title", v["video_id"]),
                "publish_at": p_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "label": _format_local_label(p_dt, tz),
            })
        else:
            to_schedule.append((v, "Conflitto <24h con altro video"))

    for v in unscheduled:
        to_schedule.append((v, "Privato senza programmazione"))

    proposed_items = []
    total_booked_init = sum(len(v) for v in anchor_booked_by_fmt.values())
    search_days = max(45, (len(to_schedule) + total_booked_init) * 3 + 14)

    for v, reason in to_schedule:
        fk = _format_booked_key(bool(v.get("is_short")))
        plat = fk
        fmt_booked = anchor_booked_by_fmt.setdefault(fk, [])
        market_hint = v.get("default_audio_language") or v.get("default_language") or "Italian"
        slot_tz = smart_scheduler.resolve_timezone(market_hint)

        raw_iso, _ = smart_scheduler.compute_best_schedule(
            plat,
            artist=artist_label,
            market=market_hint,
            now_utc=now_utc,
            min_lead_hours=2.0,
            preferred_local_hour=best_hour,
            preferred_weekdays=best_days,
            booked_datetimes_utc=fmt_booked,
            min_gap_hours=min_gap_hours,
            search_days=search_days,
        )
        raw_dt = smart_scheduler.parse_utc_iso(raw_iso) or (now_utc + timedelta(hours=2))
        safe_dt, safe_iso, safe_lbl = _ensure_min_gap(raw_dt, fmt_booked, slot_tz, min_gap_hours=min_gap_hours)
        fmt_booked.append(safe_dt)

        cur_dt = smart_scheduler.parse_utc_iso(v.get("publish_at", ""))
        proposed_items.append({
            "video_id": v["video_id"],
            "title": str(v.get("title") or v["video_id"])[:100],
            "is_short": bool(v.get("is_short")),
            "current_publish_at": cur_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if cur_dt else "",
            "current_label": _format_local_label(cur_dt, slot_tz) if cur_dt else "",
            "proposed_publish_at": safe_iso,
            "proposed_label": safe_lbl,
            "reason": reason,
        })

    proposed_items.sort(key=lambda x: x["proposed_publish_at"])

    return {
        "channel": channel_key,
        "artist": artist_label,
        "min_gap_hours": min_gap_hours,
        "total_private": len(private_videos or []),
        "latest_public_at": latest_public_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if latest_public_dt else "",
        "latest_public_label": _format_local_label(latest_public_dt, tz) if latest_public_dt else "",
        "kept_items": kept_items,
        "items": proposed_items,
    }


def build_schedule_proposal_html(proposal: dict) -> str:
    artist = proposal.get("artist") or ("ItPhonk" if proposal.get("channel") == "itphonk" else "spim ai project")
    items = proposal.get("items") or []
    kept = proposal.get("kept_items") or []
    gap_h = int(round(float(proposal.get("min_gap_hours") or MIN_GAP_HOURS)))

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


def send_schedule_proposal_telegram(proposal: dict):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    kb = {
        "inline_keyboard": [[
            {"text": f"✅ Approva e Programma ({len(proposal.get('items') or [])})", "callback_data": f"ytsch_apply:{proposal['id']}"},
            {"text": "⏭️ Ignora", "callback_data": f"ytsch_ignore:{proposal['id']}"},
        ]]
    }
    yac.tg_post_safe(
        TELEGRAM_TOKEN,
        "sendMessage",
        payload={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": build_schedule_proposal_html(proposal),
            "parse_mode": "HTML",
            "reply_markup": kb,
            "disable_web_page_preview": True,
        },
    )


def main():
    proposals = yac.load_json(SCHEDULE_PROPOSALS_FILE, [])
    if not isinstance(proposals, list):
        proposals = []

    ts = int(time.time())
    created = []
    ok_channels = []

    for channel_key in ("itphonk", "spim"):
        artist_label = "ItPhonk" if channel_key == "itphonk" else "spim ai project"
        try:
            youtube = yac.get_youtube_service(channel_key)
            if not youtube:
                continue

            privs, latest_pub = fetch_channel_schedule_snapshot(youtube)
            tz = smart_scheduler.resolve_timezone("Italian")
            yt_sched_info = smart_scheduler.analyze_youtube_channel_schedule(youtube, tz=tz)
            plan = plan_channel_private_schedule(
                channel_key,
                privs,
                latest_public_dt=latest_pub,
                yt_sched_info=yt_sched_info,
                min_gap_hours=MIN_GAP_HOURS,
            )

            modified_vids = (
                audit_cooldown.extract_modified_ids(proposals, id_keys=("video_id",), cooldown_days=7.0)
                | audit_cooldown.load_cross_audit_modified_ids("youtube", cooldown_days=7.0)
            )
            if modified_vids and plan.get("items"):
                before_sch = len(plan["items"])
                plan["items"] = [
                    it for it in plan["items"]
                    if str(it.get("video_id") or "").strip() not in modified_vids
                ]
                skipped_sch = before_sch - len(plan["items"])
                if skipped_sch:
                    print(f"[YT Schedule] {artist_label}: saltati {skipped_sch} video gia modificati negli ultimi 7 giorni.")

            if not plan["items"]:
                ok_channels.append(f"{artist_label} ({plan['total_private']} privati, tutti OK ≥ {int(MIN_GAP_HOURS)}h)")
                print(f"[YT Schedule] {artist_label}: nessuna riprogrammazione necessaria ({plan['total_private']} privati).")
                continue

            # Marca eventuali vecchie proposte pending dello stesso canale come superseded
            for old in proposals:
                if isinstance(old, dict) and old.get("channel") == channel_key and old.get("status") == "pending":
                    old["status"] = "superseded"

            proposal = {
                "id": f"sch_{ts}_{channel_key}",
                "status": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
                **plan,
            }
            proposals.append(proposal)
            created.append(proposal)
            send_schedule_proposal_telegram(proposal)
            print(f"[YT Schedule] Inviata proposta {proposal['id']} ({len(plan['items'])} video).")
        except Exception as e:
            print(f"[!] Errore verifica programmazione privati per {channel_key}: {e}")

    if len(proposals) > 30:
        proposals = proposals[-30:]
    yac.save_json(SCHEDULE_PROPOSALS_FILE, proposals)

    if not created and NOTIFY_IF_EMPTY and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        summary = " | ".join(ok_channels) if ok_channels else "nessun canale verificato"
        yac.tg_post_safe(
            TELEGRAM_TOKEN,
            "sendMessage",
            payload={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": (
                    f"⏰ <b>Verifica Video Privati completata</b>\n"
                    f"✅ Nessuna nuova programmazione richiesta ({html.escape(summary)})."
                ),
                "parse_mode": "HTML",
            },
        )

    if os.environ.get("FORCE_SCHEDULE", "").strip().lower() in ("1", "true", "yes", "force"):
        try:
            import yt_schedule_apply

            props_now = yac.load_json(SCHEDULE_PROPOSALS_FILE, [])
            if not isinstance(props_now, list):
                props_now = []
            for item in props_now:
                if isinstance(item, dict) and item.get("status") == "pending" and item.get("id"):
                    yt_schedule_apply.main(proposal_id=str(item["id"]))
        except Exception as exc:
            print(f"⚠️ Errore applicazione forzata yt_schedule: {exc}")


if __name__ == "__main__":
    main()
