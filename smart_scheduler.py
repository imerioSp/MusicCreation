from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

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
    "uk": "Europe/London",
}

# Giorni migliori di default (0=Lun, 1=Mar, 2=Mer, 3=Gio, 4=Ven, 5=Sab, 6=Dom) ordinati per priorita
PLATFORM_BEST_DAYS = {
    "youtube": {
        "itphonk": [4, 5, 3, 1, 6],  # Ven, Sab, Gio, Mar, Dom
        "spim": [4, 3, 5, 6, 1],     # Ven, Gio, Sab, Dom, Mar
    },
    "youtube_short": {
        "itphonk": [4, 5, 3, 1, 6],
        "spim": [4, 3, 5, 6, 1],
    },
    "tiktok": {
        "itphonk": [4, 1, 3, 5, 6],  # Ven, Mar, Gio, Sab, Dom
        "spim": [1, 3, 4, 5, 6],     # Mar, Gio, Ven, Sab, Dom
    },
    "instagram": {
        "itphonk": [4, 2, 5, 3, 6],  # Ven, Mer, Sab, Gio, Dom
        "spim": [2, 4, 5, 6, 1],     # Mer, Ven, Sab, Dom, Mar
    },
    "threads": {
        "itphonk": [4, 2, 0, 6, 3],  # Ven, Mer, Lun, Dom, Gio
        "spim": [2, 4, 6, 0, 1],     # Mer, Ven, Dom, Lun, Mar
    },
}

# Fasce orarie di picco (ora, minuto) nel fuso del mercato target
PLATFORM_SLOTS = {
    "youtube": {
        "itphonk": {"weekday": [(19, 0), (21, 0)], "weekend": [(16, 0), (19, 30)]},
        "spim": {"weekday": [(18, 0), (20, 30)], "weekend": [(15, 0), (18, 30)]},
    },
    "youtube_short": {
        "itphonk": {"weekday": [(19, 30), (21, 30)], "weekend": [(16, 30), (20, 0)]},
        "spim": {"weekday": [(18, 30), (21, 0)], "weekend": [(15, 30), (19, 0)]},
    },
    "tiktok": {
        "itphonk": {"weekday": [(19, 30), (21, 30)], "weekend": [(17, 0), (20, 30)]},
        "spim": {"weekday": [(18, 30), (20, 30)], "weekend": [(16, 0), (19, 30)]},
    },
    "instagram": {
        "itphonk": {"weekday": [(12, 30), (19, 0), (21, 0)], "weekend": [(12, 0), (18, 30)]},
        "spim": {"weekday": [(12, 30), (18, 0), (20, 0)], "weekend": [(12, 0), (18, 0)]},
    },
    "threads": {
        "itphonk": {"weekday": [(13, 0), (19, 15), (21, 15)], "weekend": [(12, 30), (19, 0)]},
        "spim": {"weekday": [(13, 0), (18, 15), (20, 15)], "weekend": [(12, 30), (18, 15)]},
    },
}


def resolve_timezone(market: str) -> ZoneInfo:
    key = str(market or "Italian").strip().lower()
    for token, tz_name in MARKET_TIMEZONES.items():
        if token in key:
            return ZoneInfo(tz_name)
    return ZoneInfo("Europe/Rome")


def parse_utc_iso(iso_str: str) -> datetime | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def analyze_youtube_channel_schedule(youtube_service, tz: ZoneInfo, min_videos: int = 6) -> dict:
    """
    Analizza gli ultimi 50 video del canale YouTube in una singola passata:
    - best_hour: ora locale con views/giorno medie piu alte
    - best_weekdays: lista giorni della settimana (0=Lun..6=Dom) ordinati per resa
    - booked_datetimes: lista di datetime UTC dei video gia programmati (publishAt futuro)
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

            # Rileva il backlog gia programmato su YouTube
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
            by_hour[local_dt.hour].append(vpd)
            by_day[local_dt.weekday()].append(vpd)

        result["booked_datetimes"] = sorted(booked)

        if sum(len(v) for v in by_hour.values()) >= min_videos:
            elig_h = {h: vals for h, vals in by_hour.items() if len(vals) >= 2} or by_hour
            best_h = max(elig_h, key=lambda h: sum(elig_h[h]) / len(elig_h[h]))
            if 9 <= best_h <= 23:
                result["best_hour"] = best_h

            elig_d = {d: vals for d, vals in by_day.items() if len(vals) >= 2} or by_day
            ranked_days = sorted(elig_d, key=lambda d: sum(elig_d[d]) / len(elig_d[d]), reverse=True)
            if ranked_days:
                result["best_weekdays"] = ranked_days[:4]

        return result
    except Exception as e:
        print(f"[Scheduler] Analisi canale/backlog YouTube saltata ({e}), uso default ottimali.")
        return result


def detect_best_youtube_hour(youtube_service, tz: ZoneInfo, min_videos: int = 6) -> int | None:
    """Wrapper retrocompatibile: restituisce solo l'ora migliore del canale YouTube."""
    return analyze_youtube_channel_schedule(youtube_service, tz, min_videos=min_videos)["best_hour"]


def compute_best_schedule(
    platform: str,
    artist: str = "spim ai project",
    market: str = "Italian",
    now_utc: datetime | None = None,
    min_lead_hours: float = 2.0,
    not_before_utc: datetime | None = None,
    preferred_local_hour: int | None = None,
    preferred_weekdays: list[int] | None = None,
    booked_datetimes_utc: list[datetime] | None = None,
    min_gap_hours: float = 20.0,
    search_days: int = 14,
) -> tuple[str, str]:
    """
    Calcola il giorno e l'orario migliori evitando collisioni con il backlog gia programmato.
    Restituisce: (iso_utc_z, human_local_label) es. ("2026-11-27T17:00:00Z", "Ven 27/11 18:00 CET").
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    tz = resolve_timezone(market)
    earliest_utc = now_utc + timedelta(hours=min_lead_hours)
    if not_before_utc and not_before_utc > earliest_utc:
        earliest_utc = not_before_utc

    earliest_local = earliest_utc.astimezone(tz)
    ch_key = "itphonk" if "itphonk" in str(artist or "").lower() else "spim"
    plat_key = platform.lower()
    plat_cfg = PLATFORM_SLOTS.get(plat_key, PLATFORM_SLOTS["youtube"]).get(ch_key)
    best_days = preferred_weekdays or PLATFORM_BEST_DAYS.get(plat_key, PLATFORM_BEST_DAYS["youtube"]).get(ch_key)

    booked_utc = [b.astimezone(timezone.utc) for b in (booked_datetimes_utc or []) if b]
    booked_local_dates = {b.astimezone(tz).date() for b in booked_utc}
    min_gap_sec = max(0.0, float(min_gap_hours) * 3600.0)

    def _is_free(cand_local: datetime) -> bool:
        if cand_local.date() in booked_local_dates:
            return False
        cand_u = cand_local.astimezone(timezone.utc)
        for b in booked_utc:
            if abs((cand_u - b).total_seconds()) < min_gap_sec:
                return False
        return True

    # Valuta i giorni liberi nei prossimi search_days:
    # bilancia urgenza (day_offset) e qualita del giorno (ranking in best_days).
    # Un giorno top entro +1/+2 giorni batte un giorno debole oggi, ma senza rimandare troppo un trend.
    scored_candidates = []
    for day_offset in range(0, max(1, search_days)):
        day_date = (earliest_local + timedelta(days=day_offset)).date()
        is_weekend = day_date.weekday() >= 5
        slots = list(plat_cfg["weekend" if is_weekend else "weekday"])

        if preferred_local_hour is not None:
            minute = 30 if plat_key == "youtube_short" else 0
            slots = [(preferred_local_hour, minute)] + slots

        day_rank = best_days.index(day_date.weekday()) if day_date.weekday() in best_days else len(best_days) + 2
        # Bonus per i giorni migliori (max +2.6 punti sul top day), penalita -1.2 per ogni giorno di attesa
        day_quality = max(0.0, (len(best_days) - day_rank) * 0.65)
        score = day_quality - (day_offset * 1.2)

        for slot_idx, (hr, mn) in enumerate(slots):
            cand_local = datetime(day_date.year, day_date.month, day_date.day, hr, mn, tzinfo=tz)
            if cand_local >= earliest_local and _is_free(cand_local):
                # Leggera preferenza per il primo slot orario del giorno
                scored_candidates.append((score - slot_idx * 0.1, -cand_local.timestamp(), cand_local))
                break

    if scored_candidates:
        scored_candidates.sort(reverse=True)
        chosen_local = scored_candidates[0][2]
    else:
        chosen_local = (earliest_local + timedelta(minutes=15)).replace(second=0, microsecond=0)

    chosen_utc = chosen_local.astimezone(timezone.utc)
    iso_utc = chosen_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    day_names = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]
    human_local = f"{day_names[chosen_local.weekday()]} {chosen_local.strftime('%d/%m %H:%M %Z')}"
    return iso_utc, human_local
