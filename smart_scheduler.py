"""Calcolo degli orari di pubblicazione migliori per piattaforma."""

import channels
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import math
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Policy YouTube condivisa (decisione vincolante): max 3 uscite/giorno per piattaforma, distanza >= 6 ore.
YT_MIN_GAP_HOURS = 6.0
YT_MAX_PER_DAY = 3


from core_utils import atomic_write_json, load_json_safe
from state_paths import state_path

SCHEDULER_PROFILE_FILE = state_path("scheduler_profile.json")

MARKET_TIMEZONES = {
    "italian": "Europe/Rome",
    "italy": "Europe/Rome",
    "it": "Europe/Rome",
    "czech": "Europe/Prague",
    "cs": "Europe/Prague",
    "german": "Europe/Berlin",
    "de": "Europe/Berlin",
    "french": "Europe/Paris",
    "fr": "Europe/Paris",
    "spanish": "Europe/Madrid",
    "es": "Europe/Madrid",
    "polish": "Europe/Warsaw",
    "pl": "Europe/Warsaw",
    "greek": "Europe/Athens",
    "el": "Europe/Athens",
    "albanian": "Europe/Tirane",
    "sq": "Europe/Tirane",
    "romanian": "Europe/Bucharest",
    "ro": "Europe/Bucharest",
    "english": "America/New_York",
    "en": "America/New_York",
    "global": "America/New_York",
    "us": "America/New_York",
    "usa": "America/New_York",
    "uk": "Europe/London",
}

# Finestre di picco dedicate per mercato (ore locali del mercato target)
MARKET_PEAK_SLOTS = {
    "italian": [(19, 0), (20, 30), (13, 0)],          # 13:00-14:00 o 19:00-20:30 CET
    "english_global": [(17, 0), (19, 0), (21, 0)],    # 17:00-21:00 EST (= 23:00-03:00 CET)
    "spanish": [(20, 0), (21, 30), (22, 30)],         # 20:00-23:00 CET (pomeriggio LATAM + sera Spagna)
}

# Giorni migliori di default (0=Lun, 1=Mar, 2=Mer, 3=Gio, 4=Ven, 5=Sab, 6=Dom) ordinati per priorita
PLATFORM_BEST_DAYS = {
    "youtube": {
        "channel_b": [4, 5, 3, 1, 6],  # Ven, Sab, Gio, Mar, Dom
        "channel_a": [4, 3, 5, 6, 1],     # Ven, Gio, Sab, Dom, Mar
    },
    "youtube_short": {
        "channel_b": [4, 5, 3, 1, 6],
        "channel_a": [4, 3, 5, 6, 1],
    },
    "tiktok": {
        "channel_b": [4, 1, 3, 5, 6],  # Ven, Mar, Gio, Sab, Dom
        "channel_a": [1, 3, 4, 5, 6],     # Mar, Gio, Ven, Sab, Dom
    },
    "instagram": {
        "channel_b": [4, 2, 5, 3, 6],  # Ven, Mer, Sab, Gio, Dom
        "channel_a": [2, 4, 5, 6, 1],     # Mer, Ven, Sab, Dom, Mar
    },
    "threads": {
        "channel_b": [4, 2, 0, 6, 3],  # Ven, Mer, Lun, Dom, Gio
        "channel_a": [2, 4, 6, 0, 1],     # Mer, Ven, Dom, Lun, Mar
    },
}

# Fasce orarie di picco (ora, minuto) nel fuso del mercato target
PLATFORM_SLOTS = {
    "youtube": {
        "channel_b": {"weekday": [(19, 0), (21, 0)], "weekend": [(16, 0), (19, 30)]},
        "channel_a": {"weekday": [(18, 0), (20, 30)], "weekend": [(15, 0), (18, 30)]},
    },
    "youtube_short": {
        "channel_b": {"weekday": [(19, 30), (21, 30)], "weekend": [(16, 30), (20, 0)]},
        "channel_a": {"weekday": [(18, 30), (21, 0)], "weekend": [(15, 30), (19, 0)]},
    },
    "tiktok": {
        "channel_b": {"weekday": [(19, 30), (21, 30)], "weekend": [(17, 0), (20, 30)]},
        "channel_a": {"weekday": [(18, 30), (20, 30)], "weekend": [(16, 0), (19, 30)]},
    },
    "instagram": {
        "channel_b": {"weekday": [(12, 30), (19, 0), (21, 0)], "weekend": [(12, 0), (18, 30)]},
        "channel_a": {"weekday": [(12, 30), (18, 0), (20, 0)], "weekend": [(12, 0), (18, 0)]},
    },
    "threads": {
        "channel_b": {"weekday": [(13, 0), (19, 15), (21, 15)], "weekend": [(12, 30), (19, 0)]},
        "channel_a": {"weekday": [(13, 0), (18, 15), (20, 15)], "weekend": [(12, 30), (18, 15)]},
    },
}


def resolve_timezone(market: str):
    # Confronto per parola intera ("it" non deve fare match dentro "British").
    words = set(re.findall(r"[a-z]+", str(market or "Italian").lower()))
    tz_name = "Europe/Rome"
    for token, candidate in MARKET_TIMEZONES.items():
        if token in words:
            tz_name = candidate
            break
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=1), name="CET")


def resolve_market_bucket(market: str) -> str:
    words = set(re.findall(r"[a-z]+", str(market or "Italian").lower()))
    if words & {"english", "en", "global", "us", "usa"}:
        return "english_global"
    if words & {"spanish", "es", "latam"}:
        return "spanish"
    return "italian"


def get_market_peak_slots(market: str, platform: str = "youtube") -> list[tuple[int, int]]:
    bucket = resolve_market_bucket(market)
    return list(MARKET_PEAK_SLOTS.get(bucket, MARKET_PEAK_SLOTS["italian"]))


def compute_release_day_sync_schedule(
    artist: str = channels.A(),
    market: str = "Italian",
    now_utc: datetime | None = None,
    booked_by_platform: dict[str, list[datetime]] | None = None,
    min_gap_hours: float = YT_MIN_GAP_HOURS,
) -> dict[str, dict[str, str]]:
    """
    Sincronia cross-platform nel giorno di release:
    - Mantiene gap >= 6h e max 3 uscite/giorno da altri brani gia programmati sullo stesso canale.
    - Concentra YT 16:9, YT Short, TikTok, Instagram Reel e Threads dello STESSO brano
      nella stessa giornata di uscita per massimizzare il picco di ricerche su Spotify.
    - Calcola anche gli slot Content Waterfall a Giorno +3 e Giorno +7.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    tz = resolve_timezone(market)
    booked_map = booked_by_platform or {}
    all_other_tracks_utc: list[datetime] = []
    for dts in booked_map.values():
        for dt in dts or []:
            if dt:
                all_other_tracks_utc.append(dt.astimezone(timezone.utc))

    anchor_iso, anchor_lbl = compute_best_schedule(
        "youtube",
        artist=artist,
        market=market,
        now_utc=now_utc,
        booked_datetimes_utc=all_other_tracks_utc,
        min_gap_hours=min_gap_hours,
        search_days=21,
    )
    anchor_dt = parse_utc_iso(anchor_iso) or (now_utc + timedelta(hours=2))
    day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]

    def _fmt(dt_u: datetime) -> dict[str, str]:
        loc = dt_u.astimezone(tz)
        return {
            "iso_utc": dt_u.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "label": f"{day_names[loc.weekday()]} {loc.strftime('%d/%m %H:%M %Z')}",
        }

    # YouTube: stesso giorno ma >= 6h di distanza (policy vincolante).
    yt_short_dt = _next_free_slot(
        anchor_dt + timedelta(hours=6),
        all_other_tracks_utc + [anchor_dt],
        tz,
        min_gap_hours=YT_MIN_GAP_HOURS,
        max_per_day=YT_MAX_PER_DAY,
    )

    social_chosen: list[datetime] = []

    def _social_slot(platform: str, offset_minutes: int) -> datetime:
        booked = list(booked_map.get(platform) or []) + social_chosen
        slot = _next_free_slot(
            anchor_dt + timedelta(minutes=offset_minutes),
            booked,
            tz,
            min_gap_hours=0.25,
            max_per_day=YT_MAX_PER_DAY,
        )
        social_chosen.append(slot)
        return slot

    tiktok_dt = _social_slot("tiktok", 30)
    instagram_dt = _social_slot("instagram", 45)
    threads_dt = _social_slot("threads", 60)
    waterfall3_dt = _next_free_slot(
        anchor_dt + timedelta(days=3), all_other_tracks_utc + [anchor_dt, yt_short_dt], tz
    )
    waterfall7_dt = _next_free_slot(
        anchor_dt + timedelta(days=7), all_other_tracks_utc + [anchor_dt, yt_short_dt], tz
    )
    return {
        "youtube": {"iso_utc": anchor_iso, "label": anchor_lbl},
        "youtube_short": _fmt(yt_short_dt),
        "tiktok": _fmt(tiktok_dt),
        "instagram": _fmt(instagram_dt),
        "threads": _fmt(threads_dt),
        "waterfall_day3": _fmt(waterfall3_dt),
        "waterfall_day7": _fmt(waterfall7_dt),
    }


def parse_utc_iso(iso_str: str) -> datetime | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _safe_float(value, default: float = 0.0) -> float:
    """Converte un valore (anche stringa da JSON AI) in float, senza sollevare eccezioni."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def load_scheduler_profile(path: str  = None) -> dict:
    if not path:
        path = SCHEDULER_PROFILE_FILE
    data = load_json_safe(path, None)
    if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
        return data
    return {"version": 1, "updated_at": None, "profiles": {}}


def save_scheduler_profile(profile: dict, path: str  = None) -> None:
    if not path:
        path = SCHEDULER_PROFILE_FILE
    atomic_write_json(path, profile)


def _recency_weight(pub_utc: datetime, now_utc: datetime, half_life_days: float = 60.0) -> float:
    age_days = max(0.0, (now_utc - pub_utc).total_seconds() / 86400.0)
    return math.pow(0.5, age_days / max(1.0, half_life_days))


def _weighted_robust_score(samples: list[tuple[float, float]]) -> float:
    """Media pesata con smorzamento logaritmico per impedire che un singolo outlier domini la fascia."""
    if not samples:
        return 0.0
    num = sum(math.log1p(max(0.0, val)) * w for val, w in samples)
    den = sum(w for _, w in samples)
    return num / max(den, 1e-6)


def _rank_slots_from_records(records: list[tuple[datetime, float]], tz, now_utc: datetime, min_samples: int = 4) -> dict | None:
    if len(records) < min_samples:
        return None

    by_hour: dict[int, list[tuple[float, float]]] = defaultdict(list)
    by_day: dict[int, list[tuple[float, float]]] = defaultdict(list)

    for dt_utc, raw_score in records:
        if raw_score <= 0:
            continue
        loc = dt_utc.astimezone(tz)
        w = _recency_weight(dt_utc, now_utc)
        if 9 <= loc.hour <= 23:
            by_hour[loc.hour].append((raw_score, w))
        by_day[loc.weekday()].append((raw_score, w))

    if not by_hour or not by_day:
        return None

    elig_h = {h: vals for h, vals in by_hour.items() if len(vals) >= 2} or by_hour
    ranked_hours = sorted(elig_h, key=lambda h: _weighted_robust_score(elig_h[h]), reverse=True)[:2]

    elig_d = {d: vals for d, vals in by_day.items() if len(vals) >= 2} or by_day
    ranked_days = sorted(elig_d, key=lambda d: _weighted_robust_score(elig_d[d]), reverse=True)[:4]

    avg_score = round(sum(s for _, s in records) / len(records), 2)
    return {
        "best_hours": ranked_hours,
        "best_weekdays": ranked_days,
        "samples": len(records),
        "avg_score": avg_score,
    }


def adapt_schedule_profile(
    history_path: str = state_path("history.json"),
    yt_proposals_path: str = state_path("yt_audit_proposals.json"),
    social_proposals_path: str = state_path("social_audit_proposals.json"),
    profile_path: str  = None,
    market: str = "Italian",
    min_samples: int = 4,
    now_utc: datetime | None = None,
) -> str:
    """
    Analizza i rendimenti reali salvati nei file di stato del repository e aggiorna
    scheduler_profile.json con le fasce orarie e i giorni migliori per piattaforma e canale.
    """
    if not profile_path:
        profile_path = SCHEDULER_PROFILE_FILE
    now_utc = now_utc or datetime.now(timezone.utc)
    tz = resolve_timezone(market)
    buckets: dict[tuple[str, str], list[tuple[datetime, float]]] = defaultdict(list)
    seen_yt_ids = set()

    # 1) Dati reali da yt_audit_proposals.json (views_per_day + engagement_rate + published_at)
    yt_props = load_json_safe(yt_proposals_path, [])
    if isinstance(yt_props, list):
        for p in yt_props:
            if not isinstance(p, dict) or p.get("kind") == "channel_meta":
                continue
            cur = p.get("current") or {}
            vid = str(p.get("video_id") or cur.get("video_id") or "")
            if not vid or vid in seen_yt_ids:
                continue
            pub_dt = parse_utc_iso(cur.get("published_at") or "")
            vpd = _safe_float(cur.get("views_per_day") or 0.0, 0.0)
            eng = _safe_float(cur.get("engagement_rate") or 0.0, 0.0)
            if not pub_dt or vpd <= 0:
                continue
            seen_yt_ids.add(vid)
            ch_key = "channel_b" if channels.is_b(p.get("channel") or "") else "channel_a"
            plat = "youtube_short" if cur.get("is_short") else "youtube"
            perf_score = vpd * (1.0 + min(eng * 5.0, 1.0))
            buckets[(plat, ch_key)].append((pub_dt, perf_score))

    # 2) Dati reali da history.json (yt_stats.score + timestamp rilascio)
    history = load_json_safe(history_path, [])
    if isinstance(history, list):
        for h in history:
            if not isinstance(h, dict):
                continue
            vids_h = h.get("youtube_video_ids") or []
            if any(str(v) in seen_yt_ids for v in vids_h):
                continue
            yt_stats = h.get("yt_stats") or {}
            if not isinstance(yt_stats, dict):
                continue
            score = _safe_float(yt_stats.get("score") or yt_stats.get("views_per_day") or yt_stats.get("views") or 0.0, 0.0)
            pub_dt = parse_utc_iso(
                h.get("yt_published_at")
                or yt_stats.get("published_at")
                or h.get("published_at")
                or h.get("created_at")
                or ""
            )
            if not pub_dt or score <= 0:
                continue
            ch_key = "channel_b" if channels.is_b(h.get("channel") or "") else "channel_a"
            buckets[("youtube", ch_key)].append((pub_dt, score))

    # 3) Dati social da social_audit_proposals.json (slot + SEO score + approvazione)
    soc_props = load_json_safe(social_proposals_path, [])
    if isinstance(soc_props, list):
        for p in soc_props:
            if not isinstance(p, dict) or p.get("kind") == "bio_seo":
                continue
            cur = p.get("current") or {}
            due_dt = parse_utc_iso(cur.get("due_at") or p.get("created_at") or "")
            plat = str(p.get("platform") or "").lower()
            if not due_dt or plat not in ("instagram", "tiktok", "threads"):
                continue
            ch_key = "channel_b" if channels.is_b(p.get("channel") or "") else "channel_a"
            base_sc = _safe_float(cur.get("seo_score") or 50.0, 50.0)
            if p.get("status") in ("applied", "approved_copy_sent"):
                base_sc *= 1.15
            elif p.get("status") == "rejected":
                base_sc *= 0.65
            buckets[(plat, ch_key)].append((due_dt, max(1.0, base_sc)))

    existing = load_scheduler_profile(profile_path)
    new_profiles: dict[str, dict] = {}
    learned_count = 0

    for (plat, ch_key), recs in buckets.items():
        ranked = _rank_slots_from_records(recs, tz, now_utc, min_samples=min_samples)
        if ranked:
            new_profiles.setdefault(plat, {})[ch_key] = ranked
            learned_count += 1

    # Cross-pollination: se un canale ha dati YouTube solidi ma non abbastanza campioni social,
    # propaga il picco orario reale come segnale leggero su youtube_short / tiktok / instagram / threads.
    for ch_key in ("channel_b", "channel_a"):
        yt_prof = (new_profiles.get("youtube") or {}).get(ch_key)
        if not yt_prof or not yt_prof.get("best_hours"):
            continue
        base_hr = yt_prof["best_hours"][0]
        for derived_plat in ("youtube_short", "tiktok", "instagram", "threads"):
            if derived_plat not in new_profiles or ch_key not in new_profiles[derived_plat]:
                new_profiles.setdefault(derived_plat, {})[ch_key] = {
                    "best_hours": [base_hr],
                    "best_weekdays": yt_prof["best_weekdays"],
                    "samples": yt_prof["samples"],
                    "avg_score": yt_prof["avg_score"],
                    "derived_from": "youtube",
                }

    if not new_profiles:
        return f"⏭️ {profile_path} (v{existing.get('version', 1)}): campioni insufficienti per adattare gli orari."

    cur_ver = int(existing.get("version") or 1)
    updated = {
        "version": cur_ver + 1,
        "updated_at": now_utc.isoformat(),
        "previous_snapshot": {
            "version": cur_ver,
            "profiles": existing.get("profiles") or {},
        },
        "profiles": new_profiles,
    }
    save_scheduler_profile(updated, profile_path)
    return f"✅ {profile_path} → v{updated['version']}: adattate {learned_count} combinazioni piattaforma/canale."


def analyze_youtube_channel_schedule(youtube_service, *, tz, min_videos: int = 6) -> dict:
    """
    Analizza gli ultimi 50 video del canale YouTube in una singola passata:
    - best_hour: ora locale con views/giorno medie piu alte
    - best_weekdays: lista giorni della settimana (0=Lun..6=Dom) ordinati per resa
    - booked_datetimes: lista di datetime UTC dei video gia programmati (publishAt futuro)

    tz e keyword-only: va sempre passato come ``tz=`` per evitare errori posizionali.
    """
    result = {"best_hour": None, "best_weekdays": None, "booked_datetimes": []}
    if youtube_service is None:
        return result

    try:
        ch_resp = youtube_service.channels().list(part="contentDetails", mine=True).execute()
        items = ch_resp.get("items", [])
        if not items:
            return result
        uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_resp = youtube_service.playlistItems().list(
            part="contentDetails", playlistId=uploads_id, maxResults=50
        ).execute()
        vids = [it["contentDetails"]["videoId"] for it in pl_resp.get("items", [])]
        if not vids:
            return result

        v_resp = youtube_service.videos().list(
            part="snippet,statistics,status", id=",".join(vids[:50])
        ).execute()
        now_utc = datetime.now(timezone.utc)
        by_hour = defaultdict(list)
        by_day = defaultdict(list)
        booked = []

        for v in v_resp.get("items", []):
            status = v.get("status", {})
            privacy = status.get("privacyStatus")
            pub_at = parse_utc_iso(status.get("publishAt", ""))

            if privacy == "private" and pub_at and pub_at > now_utc:
                booked.append(pub_at)
                continue

            if privacy != "public":
                continue

            pub_dt = parse_utc_iso(v.get("snippet", {}).get("publishedAt", ""))
            views = int(v.get("statistics", {}).get("viewCount", 0))
            if not pub_dt or views <= 0:
                continue

            age_days = max(1.0, (now_utc - pub_dt).total_seconds() / 86400.0)
            vpd = views / age_days
            local_dt = pub_dt.astimezone(tz)
            w = _recency_weight(pub_dt, now_utc)
            by_hour[local_dt.hour].append((vpd, w))
            by_day[local_dt.weekday()].append((vpd, w))

        result["booked_datetimes"] = sorted(booked)

        if sum(len(v) for v in by_hour.values()) >= min_videos:
            elig_h = {h: vals for h, vals in by_hour.items() if len(vals) >= 2} or by_hour
            best_h = max(elig_h, key=lambda h: _weighted_robust_score(elig_h[h]))
            if 9 <= best_h <= 23:
                result["best_hour"] = best_h

            elig_d = {d: vals for d, vals in by_day.items() if len(vals) >= 2} or by_day
            ranked_days = sorted(elig_d, key=lambda d: _weighted_robust_score(elig_d[d]), reverse=True)
            if ranked_days:
                result["best_weekdays"] = ranked_days[:4]

        return result
    except Exception as e:
        print(f"[Scheduler] Analisi canale/backlog YouTube saltata ({e}), uso default ottimali.")
        return result


def detect_best_youtube_hour(youtube_service, tz, min_videos: int = 6) -> int | None:
    """Wrapper retrocompatibile: restituisce solo l'ora migliore del canale YouTube."""
    return analyze_youtube_channel_schedule(youtube_service, tz=tz, min_videos=min_videos)["best_hour"]


def has_schedule_conflict(
    candidate_utc: datetime,
    booked_datetimes_utc: list[datetime] | None,
    min_gap_hours: float = YT_MIN_GAP_HOURS,
    tz: ZoneInfo | None = None,
    max_per_day: int | None = None,
) -> bool:
    """Restituisce True se lo slot viola gap minimo o cap giornaliero per piattaforma."""
    if not candidate_utc:
        return False
    booked = [b for b in (booked_datetimes_utc or []) if b]
    cand_u = candidate_utc.astimezone(timezone.utc)
    min_gap_sec = max(0.0, float(min_gap_hours) * 3600.0)
    for b in booked:
        b_u = b.astimezone(timezone.utc)
        if abs((cand_u - b_u).total_seconds()) < min_gap_sec:
            return True
    if tz is not None and max_per_day is not None:
        day = candidate_utc.astimezone(tz).date()
        count = sum(1 for b in booked if b.astimezone(tz).date() == day)
        if count >= max(1, int(max_per_day)):
            return True
    return False


def _next_free_slot(
    candidate_utc: datetime,
    booked_datetimes_utc: list[datetime],
    tz,
    min_gap_hours: float = YT_MIN_GAP_HOURS,
    max_per_day: int = YT_MAX_PER_DAY,
    step_minutes: int = 30,
    max_steps: int = 96,
) -> datetime:
    """Sposta lo slot di ``step_minutes`` finché non viola gap/cap, con limite massimo."""
    candidate = candidate_utc
    for _ in range(max(1, max_steps)):
        if not has_schedule_conflict(
            candidate, booked_datetimes_utc, min_gap_hours=min_gap_hours, tz=tz, max_per_day=max_per_day
        ):
            return candidate
        candidate += timedelta(minutes=step_minutes)
    print(
        f"[Scheduler] Nessuno slot libero entro {max_steps} passi da {candidate_utc.isoformat()}: "
        "uso l'ultimo candidato (verificare il calendario)."
    )
    return candidate


def compute_best_schedule(
    platform: str,
    artist: str = channels.A(),
    market: str = "Italian",
    now_utc: datetime | None = None,
    min_lead_hours: float = 2.0,
    not_before_utc: datetime | None = None,
    preferred_local_hour: int | None = None,
    preferred_weekdays: list[int] | None = None,
    booked_datetimes_utc: list[datetime] | None = None,
    min_gap_hours: float = YT_MIN_GAP_HOURS,
    search_days: int = 14,
    use_learned_profile: bool = True,
    profile_path: str  = None,
) -> tuple[str, str]:
    """
    Calcola il giorno e l'orario migliori evitando collisioni con il backlog gia programmato.
    Integra automaticamente gli orari e i giorni appresi da scheduler_profile.json se disponibili.
    Restituisce: (iso_utc_z, human_local_label) es. ("2026-11-27T17:00:00Z", "Ven 27/11 18:00 CET").
    """
    if not profile_path:
        profile_path = SCHEDULER_PROFILE_FILE
    now_utc = now_utc or datetime.now(timezone.utc)
    tz = resolve_timezone(market)
    earliest_utc = now_utc + timedelta(hours=min_lead_hours)
    if not_before_utc and not_before_utc > earliest_utc:
        earliest_utc = not_before_utc

    earliest_local = earliest_utc.astimezone(tz)
    ch_key = "channel_b" if channels.is_b(artist or "") else "channel_a"
    plat_key = platform.lower()
    plat_cfg = PLATFORM_SLOTS.get(plat_key, PLATFORM_SLOTS["youtube"]).get(ch_key)
    default_days = PLATFORM_BEST_DAYS.get(plat_key, PLATFORM_BEST_DAYS["youtube"]).get(ch_key)

    learned_hours: list[int] = []
    learned_days: list[int] = []
    if use_learned_profile:
        prof = load_scheduler_profile(profile_path)
        entry = ((prof.get("profiles") or {}).get(plat_key) or {}).get(ch_key) or {}
        if isinstance(entry.get("best_hours"), list):
            learned_hours = [int(h) for h in entry["best_hours"] if isinstance(h, (int, float)) and 9 <= int(h) <= 23]
        if isinstance(entry.get("best_weekdays"), list):
            learned_days = [int(d) for d in entry["best_weekdays"] if isinstance(d, (int, float)) and 0 <= int(d) <= 6]

    if preferred_weekdays:
        best_days = list(preferred_weekdays)
    elif learned_days:
        best_days = learned_days + [d for d in default_days if d not in learned_days]
    else:
        best_days = list(default_days)

    booked_utc = [b.astimezone(timezone.utc) for b in (booked_datetimes_utc or []) if b]
    min_gap_sec = max(0.0, float(min_gap_hours) * 3600.0)
    max_per_day = YT_MAX_PER_DAY if plat_key in ("youtube", "youtube_short") else 1

    def _count_day(cand_local: datetime) -> int:
        d = cand_local.date()
        return sum(1 for b in booked_utc if b.astimezone(tz).date() == d)

    def _is_free(cand_local: datetime) -> bool:
        if _count_day(cand_local) >= max_per_day:
            return False
        cand_u = cand_local.astimezone(timezone.utc)
        for b in booked_utc:
            if abs((cand_u - b).total_seconds()) < min_gap_sec:
                return False
        return True

    def _default_minute_for_platform(p_key: str) -> int:
        if p_key in ("youtube_short", "tiktok"):
            return 30
        if p_key == "threads":
            return 15
        return 0

    scored_candidates = []
    for day_offset in range(0, max(1, search_days)):
        day_date = (earliest_local + timedelta(days=day_offset)).date()
        is_weekend = day_date.weekday() >= 5
        mkt_bucket = resolve_market_bucket(market)
        if mkt_bucket in ("english_global", "spanish"):
            slots = get_market_peak_slots(market, plat_key)
        else:
            slots = list(plat_cfg["weekend" if is_weekend else "weekday"])

        dyn_slots = []
        minute = _default_minute_for_platform(plat_key)
        if preferred_local_hour is not None:
            dyn_slots.append((preferred_local_hour, minute))
        elif learned_hours:
            for hr in learned_hours:
                dyn_slots.append((hr, minute))

        if dyn_slots:
            slots = dyn_slots + [s for s in slots if s not in dyn_slots]

        day_rank = best_days.index(day_date.weekday()) if day_date.weekday() in best_days else len(best_days) + 2
        day_quality = max(0.0, (len(best_days) - day_rank) * 0.65)
        score = day_quality - (day_offset * 1.2)

        for slot_idx, (hr, mn) in enumerate(slots):
            cand_local = datetime(day_date.year, day_date.month, day_date.day, hr, mn, tzinfo=tz)
            if cand_local >= earliest_local and _is_free(cand_local):
                scored_candidates.append((score - slot_idx * 0.1, -cand_local.timestamp(), cand_local))
                break

    if scored_candidates:
        scored_candidates.sort(reverse=True)
        chosen_local = scored_candidates[0][2]
    else:
        chosen_local = (earliest_local + timedelta(minutes=15)).replace(second=0, microsecond=0)
        if booked_utc and min_gap_sec > 0:
            latest_booked = max(booked_utc)
            min_after = max(earliest_utc, latest_booked + timedelta(seconds=min_gap_sec))
            chosen_local = min_after.astimezone(tz).replace(second=0, microsecond=0)
            max_fallback_steps = 24 * 31  # al massimo un mese di tentativi orari
            steps = 0
            while steps < max_fallback_steps and has_schedule_conflict(
                chosen_local.astimezone(timezone.utc), booked_utc, min_gap_hours=min_gap_hours, tz=tz, max_per_day=max_per_day
            ):
                chosen_local += timedelta(hours=1)
                steps += 1
            if steps >= max_fallback_steps:
                print(
                    "[Scheduler] Fallback non riuscito entro 31 giorni dal backlog: "
                    "uso lo slot dopo l'ultimo programmato, verificare il calendario."
                )

    chosen_utc = chosen_local.astimezone(timezone.utc)
    iso_utc = chosen_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
    human_local = f"{day_names[chosen_local.weekday()]} {chosen_local.strftime('%d/%m %H:%M %Z')}"
    return iso_utc, human_local


def clear_profile_cache() -> None:
    """Azzera le sole variabili private di cache profilo (escludendo funzioni e tipi)."""
    g = globals()
    for _name, _val in list(g.items()):
        if not _name.startswith("_") or callable(_val):
            continue
        up = _name.upper()
        if "CACHE" not in up and not (
            up.startswith("_PROFILE_") and any(k in up for k in ("MTIME", "DATA", "TS", "PATH"))
        ):
            continue
        if isinstance(_val, dict):
            if set(_val.keys()) <= {"path", "mtime", "data", "profile", "ts"}:
                for _k in list(_val.keys()):
                    _val[_k] = None
            else:
                _val.clear()
        elif isinstance(_val, list):
            _val.clear()
        else:
            g[_name] = None
