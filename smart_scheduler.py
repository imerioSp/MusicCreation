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


def detect_best_youtube_hour(youtube_service, tz: ZoneInfo, min_videos: int = 6) -> int | None:
    """Analizza gli ultimi 40 video pubblici del canale e restituisce l'ora locale con views/giorno medie piu alte."""
    if youtube_service is None:
        return None
    try:
        ch_resp = youtube_service.channels().list(part="contentDetails", mine=True).execute()
        items = ch_resp.get("items", [])
        if not items:
            return None
        uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_resp = youtube_service.playlistItems().list(
            part="contentDetails", playlistId=uploads_id, maxResults=40
        ).execute()
        vids = [it["contentDetails"]["videoId"] for it in pl_resp.get("items", [])]
        if len(vids) < min_videos:
            return None

        v_resp = youtube_service.videos().list(
            part="snippet,statistics,status", id=",".join(vids[:40])
        ).execute()
        now_utc = datetime.now(timezone.utc)
        by_hour = defaultdict(list)

        for v in v_resp.get("items", []):
            if v.get("status", {}).get("privacyStatus") != "public":
                continue
            pub_raw = v.get("snippet", {}).get("publishedAt", "")
            views = int(v.get("statistics", {}).get("viewCount", 0))
            if not pub_raw or views <= 0:
                continue
            pub_dt = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
            age_days = max(1.0, (now_utc - pub_dt).total_seconds() / 86400.0)
            local_hour = pub_dt.astimezone(tz).hour
            by_hour[local_hour].append(views / age_days)

        if sum(len(v) for v in by_hour.values()) < min_videos:
            return None

        # Media views/giorno per fascia oraria (preferisce ore con almeno 2 video, altrimenti migliore assoluta)
        eligible = {h: vals for h, vals in by_hour.items() if len(vals) >= 2} or by_hour
        best_hour = max(eligible, key=lambda h: sum(eligible[h]) / len(eligible[h]))
        # Evita ore notturne (01:00-08:59) frutto di upload casuali
        return best_hour if 9 <= best_hour <= 23 else None
    except Exception as e:
        print(f"[Scheduler] Analisi storica YouTube saltata ({e}), uso fasce ottimali di default.")
        return None


def compute_best_schedule(
    platform: str,
    artist: str = "spim ai project",
    market: str = "Italian",
    now_utc: datetime | None = None,
    min_lead_hours: float = 2.0,
    not_before_utc: datetime | None = None,
    preferred_local_hour: int | None = None,
) -> tuple[str, str]:
    """
    Calcola il prossimo slot ottimale e restituisce:
      (iso_utc_z, human_local_label)
    Esempio: ("2026-11-25T17:00:00Z", "25/11 18:00 CET")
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

    candidates = []
    for day_offset in range(0, 4):
        day_date = (earliest_local + timedelta(days=day_offset)).date()
        is_weekend = day_date.weekday() >= 5
        slots = list(plat_cfg["weekend" if is_weekend else "weekday"])

        if preferred_local_hour is not None:
            minute = 30 if plat_key == "youtube_short" else 0
            slots = [(preferred_local_hour, minute)] + slots

        for hr, mn in slots:
            cand_local = datetime(day_date.year, day_date.month, day_date.day, hr, mn, tzinfo=tz)
            if cand_local >= earliest_local:
                candidates.append(cand_local)

    chosen_local = min(candidates) if candidates else (earliest_local + timedelta(minutes=15)).replace(second=0, microsecond=0)
    chosen_utc = chosen_local.astimezone(timezone.utc)
    iso_utc = chosen_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    human_local = chosen_local.strftime("%d/%m %H:%M %Z")
    return iso_utc, human_local
