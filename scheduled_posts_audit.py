"""
Scansiona tutti i post e video attualmente programmati su:
  - Instagram & TikTok (Buffer GraphQL, status="scheduled")
  - YouTube Video 16:9 & Shorts (privacyStatus="private" con publishAt futuro)

Per ciascun elemento calcola uno slot alternativo ottimale (>=24h di distanza
da tutti gli altri post del canale/piattaforma), salva `scheduled_posts_queue.json`
e invia su Telegram una scheda con due pulsanti:
  - "📅 Riprogramma → <Data/Ora>" (applica la nuova data)
  - "✅ OK" (non fa nulla)

0 token AI consumati.
"""
from __future__ import annotations
import channels
import audit_cooldown

import html
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

import notify_buffer as nb
import smart_scheduler
import yt_audit_common as yac
from core_utils import atomic_write_json, clip_text, load_json_safe
from state_paths import state_path
from youtube.audit_scoring import parse_iso_duration_seconds

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

QUEUE_FILE = state_path("scheduled_posts_queue.json")
MARKET = os.environ.get("SCHEDULE_MARKET", "Italian").strip() or "Italian"
MIN_GAP_HOURS = float(os.environ.get("SCHEDULE_MIN_GAP_HOURS", "24.0"))
YT_MIN_GAP_HOURS = float(os.environ.get("YT_SCHEDULE_MIN_GAP_HOURS", str(smart_scheduler.YT_MIN_GAP_HOURS)))

_DAY_NAMES = ("Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom")


def format_local_slot(dt_utc: datetime, tz) -> str:
    loc = dt_utc.astimezone(tz)
    return f"{_DAY_NAMES[loc.weekday()]} {loc.strftime('%d/%m %H:%M %Z')}"


def format_button_slot(dt_utc: datetime, tz) -> str:
    loc = dt_utc.astimezone(tz)
    return f"{_DAY_NAMES[loc.weekday()]} {loc.strftime('%d/%m %H:%M')}"


def _fetch_buffer_scheduled_for_channel(org_id: str, channel_id: str, limit: int = 30) -> list[dict[str, Any]]:
    if not org_id or not channel_id:
        return []
    query = """
    query GetScheduledPosts($input: PostsInput!) {
      posts(input: $input) {
        edges {
          node {
            id
            text
            dueAt
            status
          }
        }
      }
    }
    """
    try:
        data = nb.buffer_graphql(
            query,
            {"input": {"organizationId": org_id, "filter": {"channelIds": [channel_id], "status": ["scheduled"]}}},
            retries=2,
        )
        edges = (data.get("posts") or {}).get("edges") or []
        out: list[dict[str, Any]] = []
        for edge in edges[:limit]:
            node = edge.get("node") or {}
            pid = str(node.get("id") or "").strip()
            due_at = str(node.get("dueAt") or "").strip()
            if pid and due_at:
                out.append({
                    "post_id": pid,
                    "text": str(node.get("text") or "").strip(),
                    "due_at": due_at,
                })
        return out
    except Exception as exc:
        print(f"[ScheduledAudit] Errore lettura Buffer canale {channel_id}: {exc}")
        return []


def collect_buffer_scheduled_items(now_utc: datetime) -> list[dict[str, Any]]:
    tok_a = os.environ.get("BUFFER_API_TOKEN", "").strip()
    tok_b = channels.buffer_token("channel_b")
    accounts = [
        ("channel_b", channels.B(), tok_b),
        ("channel_a", channels.A(), tok_a),
    ]
    items: list[dict[str, Any]] = []

    for ch_key, artist, token in accounts:
        if not token:
            continue
        with nb.use_buffer_token(token):
            try:
                buffer_channels = nb.get_buffer_channels()
            except Exception as exc:
                print(f"[ScheduledAudit] Canali Buffer non leggibili per {artist}: {exc}")
                continue

            for ch in buffer_channels:
                plat = str(ch.get("service", "")).lower()
                if plat not in ("instagram", "tiktok"):
                    continue
                org_id = str(ch.get("organizationId") or "")
                buf_ch_id = str(ch.get("id") or "")
                posts = _fetch_buffer_scheduled_for_channel(org_id, buf_ch_id, limit=30)
                for p in posts:
                    dt_u = smart_scheduler.parse_utc_iso(p["due_at"])
                    if not dt_u or dt_u <= now_utc:
                        continue
                    first_line = (p["text"].splitlines()[0] if p["text"] else "").strip() or "(Post senza testo)"
                    items.append({
                        "platform": plat,
                        "channel": ch_key,
                        "artist": artist,
                        "target_id": p["post_id"],
                        "buffer_channel_id": buf_ch_id,
                        "title": clip_text(first_line, 90),
                        "url": "",
                        "current_at": dt_u.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "best_hour": None,
                        "best_weekdays": None,
                    })
    return items


def collect_youtube_scheduled_items(now_utc: datetime, tz) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for ch_key, artist in (("channel_b", channels.B()), ("channel_a", channels.A())):
        yt = yac.get_youtube_service(ch_key)
        if not yt:
            continue
        try:
            sched_meta = smart_scheduler.analyze_youtube_channel_schedule(yt, tz)
            ch_resp = yt.channels().list(part="contentDetails", mine=True).execute()
            ch_items = ch_resp.get("items") or []
            if not ch_items:
                continue
            uploads_id = ch_items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

            video_ids: list[str] = []
            next_page = None
            while len(video_ids) < 100:
                pl_resp = yt.playlistItems().list(
                    part="contentDetails",
                    playlistId=uploads_id,
                    maxResults=50,
                    pageToken=next_page,
                ).execute()
                for pit in pl_resp.get("items") or []:
                    vid = (pit.get("contentDetails") or {}).get("videoId")
                    if vid:
                        video_ids.append(vid)
                next_page = pl_resp.get("nextPageToken")
                if not next_page:
                    break

            for i in range(0, len(video_ids), 50):
                batch = video_ids[i : i + 50]
                v_resp = yt.videos().list(
                    part="snippet,contentDetails,status",
                    id=",".join(batch),
                ).execute()
                for v in v_resp.get("items") or []:
                    status = v.get("status") or {}
                    if str(status.get("privacyStatus") or "").lower() != "private":
                        continue
                    pub_at = str(status.get("publishAt") or "").strip()
                    dt_u = smart_scheduler.parse_utc_iso(pub_at)
                    if not dt_u or dt_u <= now_utc:
                        continue
                    snip = v.get("snippet") or {}
                    title = str(snip.get("title") or v["id"]).strip()
                    desc = str(snip.get("description") or "")
                    dur_s = parse_iso_duration_seconds((v.get("contentDetails") or {}).get("duration", ""))
                    is_short = dur_s <= 60 or "#shorts" in title.lower() or "#shorts" in desc.lower()
                    vid = v["id"]
                    items.append({
                        "platform": "youtube_short" if is_short else "youtube",
                        "channel": ch_key,
                        "artist": artist,
                        "target_id": vid,
                        "buffer_channel_id": "",
                        "title": clip_text(title, 95),
                        "url": f"https://youtube.com/shorts/{vid}" if is_short else f"https://youtu.be/{vid}",
                        "current_at": dt_u.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "best_hour": sched_meta.get("best_hour"),
                        "best_weekdays": sched_meta.get("best_weekdays"),
                    })
        except Exception as exc:
            print(f"[ScheduledAudit] Errore lettura YouTube ({artist}): {exc}")
    return items


def _group_key(item: dict[str, Any]) -> tuple[str, str]:
    plat = str(item.get("platform") or "").lower()
    if plat in ("youtube_short", "shorts", "short"):
        norm_plat = "youtube_short"
    elif plat.startswith("youtube"):
        norm_plat = "youtube"
    else:
        norm_plat = plat
    return (str(item.get("channel") or ""), norm_plat)


def _effective_gap_hours(platform: str, explicit_min_gap_hours: float | None = None) -> float:
    if explicit_min_gap_hours is not None:
        return max(1.0, float(explicit_min_gap_hours))
    plat = str(platform or "").lower()
    if plat.startswith("youtube"):
        return max(1.0, float(YT_MIN_GAP_HOURS))
    return max(1.0, float(MIN_GAP_HOURS))


def compute_reschedule_proposals(
    items: list[dict[str, Any]],
    *,
    now_utc: datetime | None = None,
    market: str = MARKET,
    min_gap_hours: float | None = None,
    skip_target_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Arricchisce ogni post programmato con label locale, flag conflitto <24h e nuovo slot proposto."""
    now_utc = now_utc or datetime.now(timezone.utc)
    tz = smart_scheduler.resolve_timezone(market)

    # Raggruppa gli slot occupati per (canale, piattaforma)
    booked_by_group: dict[tuple[str, str], list[datetime]] = {}
    for it in items:
        dt = smart_scheduler.parse_utc_iso(it["current_at"])
        if dt:
            booked_by_group.setdefault(_group_key(it), []).append(dt)

    ts = int(now_utc.timestamp())
    sorted_items = sorted(items, key=lambda x: x["current_at"])
    out: list[dict[str, Any]] = []

    for idx, it in enumerate(sorted_items, start=1):
        if skip_target_ids and str(it.get("target_id") or "").strip() in skip_target_ids:
            continue
        cur_dt = smart_scheduler.parse_utc_iso(it["current_at"])
        if not cur_dt:
            continue

        gkey = _group_key(it)
        all_group_dts = list(booked_by_group.get(gkey) or [])
        # Rimuove una sola occorrenza del proprio slot per calcolare conflitti con gli altri
        other_dts = list(all_group_dts)
        if cur_dt in other_dts:
            other_dts.remove(cur_dt)

        eff_gap_h = _effective_gap_hours(it["platform"], min_gap_hours)
        gap_sec = eff_gap_h * 3600.0
        has_conflict = any(abs((cur_dt - o).total_seconds()) < gap_sec for o in other_dts)
        avoid_dts = sorted(other_dts + [cur_dt])

        prop_iso, prop_lbl = smart_scheduler.compute_best_schedule(
            platform=it["platform"],
            artist=it["artist"],
            market=market,
            now_utc=now_utc,
            min_lead_hours=2.0,
            preferred_local_hour=it.get("best_hour"),
            preferred_weekdays=it.get("best_weekdays"),
            booked_datetimes_utc=avoid_dts,
            min_gap_hours=eff_gap_h,
            search_days=30,
        )
        prop_dt = smart_scheduler.parse_utc_iso(prop_iso)

        # Garanzia deterministica: lo slot proposto dista >= 24h da tutti gli altri e non coincide col corrente
        if (
            prop_dt is None
            or any(abs((prop_dt - b).total_seconds()) < gap_sec for b in avoid_dts)
            or prop_dt <= now_utc + timedelta(hours=1)
        ):
            anchor_local = max(avoid_dts + [now_utc]).astimezone(tz)
            pref_hr = it.get("best_hour") if isinstance(it.get("best_hour"), int) else cur_dt.astimezone(tz).hour
            cand_local = (anchor_local + timedelta(days=1)).replace(
                hour=max(9, min(23, pref_hr)),
                minute=cur_dt.astimezone(tz).minute,
                second=0,
                microsecond=0,
            )
            while any(abs((cand_local.astimezone(timezone.utc) - b).total_seconds()) < gap_sec for b in avoid_dts):
                cand_local += timedelta(days=1)
            prop_dt = cand_local.astimezone(timezone.utc)
            prop_iso = prop_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            prop_lbl = format_local_slot(prop_dt, tz)

        rec = {
            "id": f"sp_{ts}_{idx:02d}",
            "status": "pending",
            "created_at": now_utc.isoformat(),
            "platform": it["platform"],
            "channel": it["channel"],
            "artist": it["artist"],
            "target_id": it["target_id"],
            "buffer_channel_id": it.get("buffer_channel_id", ""),
            "title": it["title"],
            "url": it.get("url", ""),
            "current_at": it["current_at"],
            "current_label": format_local_slot(cur_dt, tz),
            "proposed_at": prop_iso,
            "proposed_label": prop_lbl,
            "proposed_btn_label": format_button_slot(prop_dt, tz),
            "has_gap_conflict": has_conflict,
            "min_gap_hours": eff_gap_h,
        }
        out.append(rec)

    return out


def _platform_badge(platform: str) -> str:
    return {
        "instagram": "📸 Instagram",
        "tiktok": "🎵 TikTok",
        "youtube": "▶️ YouTube 16:9",
        "youtube_short": "📱 YouTube Short",
    }.get(str(platform or "").lower(), str(platform))


def build_item_card(item: dict[str, Any]) -> tuple[str, dict]:
    badge = _platform_badge(item["platform"])
    lines = [
        f"{badge} — <b>{html.escape(str(item['artist']))}</b>",
        f"📝 {html.escape(str(item['title']))}",
    ]
    if item.get("url"):
        lines.append(f"🔗 {html.escape(str(item['url']))}")
    lines.append(f"⏰ <b>Attuale:</b> <code>{html.escape(str(item['current_label']))}</code>")
    if item.get("has_gap_conflict"):
        gap_lbl = int(item.get("min_gap_hours") or _effective_gap_hours(item.get("platform", "")))
        lines.append(f"⚠️ <i>Attenzione: dista meno di {gap_lbl}h da un altro post sullo stesso canale</i>")
    lines.append(f"🔄 <b>Proposta:</b> <code>{html.escape(str(item['proposed_label']))}</code>")

    btn_date = str(item.get("proposed_btn_label") or item.get("proposed_label") or "")[:24]
    kb = {
        "inline_keyboard": [
            [{"text": f"📅 Riprogramma → {btn_date}", "callback_data": f"sched_move:{item['id']}"}],
            [{"text": "✅ OK", "callback_data": f"sched_ok:{item['id']}"}],
        ]
    }
    return "\n".join(lines)[:3900], kb


def _send_telegram(text: str, reply_markup: dict | None = None) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    payload: dict[str, Any] = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json=payload,
            timeout=15,
        )
        if not r.ok:
            payload.pop("parse_mode", None)
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json=payload,
                timeout=15,
            )
    except Exception as exc:
        print(f"[ScheduledAudit] Errore invio Telegram: {exc}")


def run_audit() -> list[dict[str, Any]]:
    now_utc = datetime.now(timezone.utc)
    tz = smart_scheduler.resolve_timezone(MARKET)

    raw_items: list[dict[str, Any]] = []
    raw_items.extend(collect_buffer_scheduled_items(now_utc))
    raw_items.extend(collect_youtube_scheduled_items(now_utc, tz))

    existing = load_json_safe(QUEUE_FILE, [])
    if not isinstance(existing, list):
        existing = []
    recently_modified_ids = (
        audit_cooldown.extract_modified_ids(
            existing, id_keys=("target_id", "video_id", "post_id"), cooldown_days=7.0, now_utc=now_utc
        )
        | audit_cooldown.load_cross_audit_modified_ids("all", cooldown_days=7.0, now_utc=now_utc)
    )
    proposals = compute_reschedule_proposals(
        raw_items,
        now_utc=now_utc,
        market=MARKET,
        min_gap_hours=None,
        skip_target_ids=recently_modified_ids,
    )

    # Mantiene solo lo storico recente di elementi gia applicati/chiusi + il nuovo snapshot
    closed = [x for x in existing if isinstance(x, dict) and x.get("status") != "pending"][-80:]
    atomic_write_json(QUEUE_FILE, closed + proposals)

    if not proposals:
        _send_telegram(
            "📅 <b>Post &amp; Video Programmati</b>\n"
            "Nessun post programmato trovato al momento su Instagram, TikTok o YouTube."
        )
        print("[ScheduledAudit] Nessun post programmato trovato.")
        return []

    n_ig = sum(1 for x in proposals if x["platform"] == "instagram")
    n_tt = sum(1 for x in proposals if x["platform"] == "tiktok")
    n_yt = sum(1 for x in proposals if x["platform"].startswith("youtube"))
    n_conf = sum(1 for x in proposals if x.get("has_gap_conflict"))

    header = (
        f"📅 <b>Post &amp; Video Programmati ({len(proposals)} totali)</b>\n"
        f"📸 Instagram: <b>{n_ig}</b> | 🎵 TikTok: <b>{n_tt}</b> | ▶️ YouTube: <b>{n_yt}</b>"
        + (f"\n⚠️ Conflitti di spaziatura rilevati: <b>{n_conf}</b>" if n_conf else "")
        + "\n\n<i>Per ogni elemento tocca <b>Riprogramma</b> per spostarlo alla data proposta oppure <b>OK</b> per lasciarlo invariato.</i>"
    )
    _send_telegram(header)

    for item in proposals:
        card_html, kb = build_item_card(item)
        _send_telegram(card_html, reply_markup=kb)

    print(f"[ScheduledAudit] Inviate {len(proposals)} schede su Telegram (IG={n_ig}, TT={n_tt}, YT={n_yt}).")
    return proposals


if __name__ == "__main__":
    run_audit()
